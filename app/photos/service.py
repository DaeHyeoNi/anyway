from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.analyzer import forward_geocode
from app.config import settings
from app.photos.images import thumbnail_name
from app.photos.models import Photo
from app.storage import delete_file, is_r2_enabled


async def get_published_photos(db: AsyncSession, country: str | None = None) -> list[Photo]:
    stmt = select(Photo).where(Photo.is_published.is_(True))
    if country:
        safe_country = country.replace("%", r"\%").replace("_", r"\_")
        stmt = stmt.where(Photo.location.ilike(f"%{safe_country}", escape="\\"))
    stmt = stmt.order_by(Photo.taken_at.desc().nullslast(), Photo.id.desc())
    result = await db.execute(stmt)
    return result.scalars().all()


async def get_all_countries(db: AsyncSession) -> list[str]:
    """location 마지막 쉼표 뒤 나라명 추출 (중복 제거, 알파벳순)"""
    result = await db.execute(
        select(Photo.location).where(Photo.is_published.is_(True), Photo.location.is_not(None))
    )
    country_set = set()
    for (location,) in result:
        if location and "," in location:
            country = location.rsplit(",", 1)[-1].strip()
            if country:
                country_set.add(country)
    return sorted(country_set)


async def get_photos_with_gps(db: AsyncSession) -> list[Photo]:
    result = await db.execute(
        select(Photo).where(
            Photo.is_published.is_(True),
            Photo.latitude.is_not(None),
            Photo.longitude.is_not(None),
        )
    )
    return result.scalars().all()


async def get_photo(photo_id: int, db: AsyncSession) -> Photo | None:
    result = await db.execute(select(Photo).where(Photo.id == photo_id))
    return result.scalar_one_or_none()


async def get_all_photos_admin(db: AsyncSession) -> list[Photo]:
    result = await db.execute(
        select(Photo).order_by(Photo.created_at.desc())
    )
    return result.scalars().all()


async def update_photo(photo_id: int, data: dict, db: AsyncSession) -> Photo | None:
    photo = await get_photo(photo_id, db)
    if not photo:
        return None
    from datetime import datetime
    prev_location = photo.location
    for field in ("title", "description", "location", "camera", "lens", "focal_length", "aperture", "shutter_speed"):
        val = data.get(field, "").strip()
        setattr(photo, field, val or None)

    # 좌표 직접 입력값 우선, 없으면 location forward geocoding
    def _to_float(v):
        try:
            return float(v.strip())
        except (ValueError, AttributeError):
            return None

    manual_lat = _to_float(data.get("latitude"))
    manual_lon = _to_float(data.get("longitude"))

    if manual_lat is not None and manual_lon is not None:
        photo.latitude, photo.longitude = manual_lat, manual_lon
    elif photo.location and photo.location != prev_location:
        coords = await forward_geocode(photo.location)
        if coords:
            photo.latitude, photo.longitude = coords
    elif not photo.location:
        photo.latitude = None
        photo.longitude = None
    iso = data.get("iso", "").strip()
    photo.iso = int(iso) if iso.isdigit() else None
    taken_at = data.get("taken_at", "").strip()
    if taken_at:
        try:
            photo.taken_at = datetime.strptime(taken_at, "%Y-%m-%d")
        except ValueError:
            pass
    else:
        photo.taken_at = None
    photo.is_published = data.get("is_published") == "on"
    tags_raw = data.get("ai_tags", "").strip()
    photo.ai_tags = [t.strip() for t in tags_raw.split(",") if t.strip()] or None
    await db.commit()
    await db.refresh(photo)
    return photo


async def delete_photo(photo_id: int, db: AsyncSession) -> bool:
    photo = await get_photo(photo_id, db)
    if not photo:
        return False
    thumbnail = thumbnail_name(photo.filename, photo.thumb_url)
    if not photo.storage_url.startswith("/storage/"):
        if not is_r2_enabled():
            raise RuntimeError("R2 연결 설정을 확인해 주세요.")
        await delete_file(f"originals/{photo.filename}")
        await delete_file(f"thumbnails/{thumbnail}")
    else:
        storage = Path(settings.storage_path)
        for path in (
            storage / "originals" / photo.filename,
            storage / "thumbnails" / thumbnail,
        ):
            path.unlink(missing_ok=True)
    await db.delete(photo)
    await db.commit()
    return True
