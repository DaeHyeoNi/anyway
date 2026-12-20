from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.exc import StaleDataError

from app.config import settings
from app.photos.geocoding import forward_geocode
from app.photos.images import thumbnail_name
from app.photos.models import Photo
from app.photos.validation import InvalidPhoto, coordinates, iso_speed, with_date
from app.storage import delete_file, is_r2_enabled, public_base_url


async def get_published_photos(
    db: AsyncSession, country: str | None = None, tag: str | None = None
) -> list[Photo]:
    stmt = select(Photo).where(Photo.is_published.is_(True))
    if country:
        stmt = stmt.where(
            func.trim(Photo.location).iendswith(country, autoescape=True, escape="\\")
        )
    if tag:
        tags = func.json_each(Photo.ai_tags).table_valued("value")
        stmt = stmt.where(
            select(1).select_from(tags).where(tags.c.value == tag).exists()
        )
    stmt = stmt.order_by(Photo.taken_at.desc().nullslast(), Photo.id.desc())
    photos = (await db.execute(stmt)).scalars().all()
    if country:
        # 끝 글자가 같은 두 나라를 구분하고 쉼표 뒤 공백 차이는 무시한다.
        return [
            photo
            for photo in photos
            if photo.location.rsplit(",", 1)[-1].strip().casefold()
            == country.casefold()
        ]
    return list(photos)


async def get_all_countries(db: AsyncSession) -> list[str]:
    """location 마지막 쉼표 뒤 나라명 추출 (중복 제거, 알파벳순)"""
    result = await db.execute(
        select(Photo.location).where(
            Photo.is_published.is_(True), Photo.location.is_not(None)
        )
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


async def get_photo(
    photo_id: int, db: AsyncSession, *, expected_filename: str | None = None
) -> Photo | None:
    photo = await db.get(Photo, photo_id)
    if photo and expected_filename is not None and photo.filename != expected_filename:
        raise StaleDataError("사진 번호가 다른 파일에 재사용되었습니다.")
    return photo


async def get_all_photos_admin(db: AsyncSession) -> list[Photo]:
    result = await db.execute(select(Photo).order_by(Photo.created_at.desc()))
    return result.scalars().all()


async def update_photo(
    photo_id: int, data: dict, db: AsyncSession, *, expected_filename: str | None = None
) -> Photo | None:
    photo = await get_photo(photo_id, db, expected_filename=expected_filename)
    if not photo:
        return None
    location = data.get("location", "").strip() or None
    date_input = data.get("taken_at", "").strip()
    taken_at = with_date(date_input, photo.taken_at) if date_input else None
    iso = iso_speed(data.get("iso", "").strip())
    coords = coordinates(data.get("latitude", ""), data.get("longitude", ""))
    if coords is None and location and location != photo.location:
        coords = await forward_geocode(location)

    for field in (
        "title",
        "description",
        "camera",
        "lens",
        "focal_length",
        "aperture",
        "shutter_speed",
    ):
        setattr(photo, field, data.get(field, "").strip() or None)
    photo.location = location
    photo.latitude, photo.longitude = coords or (None, None)
    photo.iso = iso
    photo.taken_at = taken_at
    photo.is_published = data.get("is_published") == "on"
    tags = [tag.strip() for tag in data.get("ai_tags", "").split(",") if tag.strip()]
    photo.ai_tags = list(dict.fromkeys(tags)) or None
    await db.commit()
    return photo


async def delete_photo(
    photo_id: int, db: AsyncSession, expected_filename: str | None = None
) -> bool:
    photo = await get_photo(photo_id, db, expected_filename=expected_filename)
    if not photo:
        return False
    if Path(photo.filename).name != photo.filename or photo.filename in ("", ".", ".."):
        raise InvalidPhoto("사진 파일 이름을 확인해 주세요.", 409)
    thumbnail = thumbnail_name(photo.filename, photo.thumb_url)
    original_key, thumb_key = f"originals/{photo.filename}", f"thumbnails/{thumbnail}"
    local = photo.storage_url.startswith("/storage/")
    if not local and not is_r2_enabled():
        raise InvalidPhoto("R2 연결 설정이 없어 사진을 삭제할 수 없습니다.", 503)
    base = "/storage" if local else public_base_url()
    if photo.storage_url != f"{base}/{original_key}" or (
        photo.thumb_url and photo.thumb_url != f"{base}/{thumb_key}"
    ):
        raise InvalidPhoto("등록된 사진 경로와 현재 저장소 설정이 다릅니다.", 409)

    # 썸네일 삭제 중 오류가 나면 원본과 DB 기록은 유지한다.
    if local:
        root = Path(settings.storage_path)
        (root / thumb_key).unlink(missing_ok=True)
        (root / original_key).unlink(missing_ok=True)
    else:
        await delete_file(thumb_key)
        await delete_file(original_key)
    await db.delete(photo)
    await db.commit()
    return True
