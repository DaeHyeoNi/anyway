from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.photos.models import Photo
from app.photos.service import (
    get_all_countries,
    get_photo,
    get_photos_with_gps,
    get_published_photos,
)
from app.views import templates

router = APIRouter(prefix="/photos", tags=["photos"])


def _gallery_url(country: str | None = None, tag: str | None = None) -> str:
    values = {"country": country, "tag": tag}
    query = urlencode({key: value for key, value in values.items() if value})
    return f"/photos/?{query}" if query else "/photos/"


@router.get("/")
async def photo_list(
    request: Request,
    country: str | None = None,
    tag: str | None = None,
    db: AsyncSession = Depends(get_db),
):
    partial = (
        request.headers.get("HX-Request") == "true"
        and request.headers.get("HX-History-Restore-Request") != "true"
    )
    return templates.TemplateResponse(
        request,
        "photos/_results.html" if partial else "photos/index.html",
        {
            "photos": await get_published_photos(db, country=country, tag=tag),
            "all_countries": await get_all_countries(db),
            "active_country": country,
            "active_tag": tag,
            "gallery_url": _gallery_url,
        },
        headers={"Vary": "HX-Request, HX-History-Restore-Request"},
    )


@router.get("/map")
async def photo_map(request: Request, db: AsyncSession = Depends(get_db)):
    photos = await get_photos_with_gps(db)
    return templates.TemplateResponse(request, "photos/map.html", {"photos": photos})


async def published_photo(photo_id: int, db: AsyncSession = Depends(get_db)) -> Photo:
    photo = await get_photo(photo_id, db)
    if not photo or not photo.is_published:
        raise HTTPException(status_code=404)
    return photo


@router.get("/{photo_id}/data")
async def photo_data(photo: Photo = Depends(published_photo)):
    taken = photo.taken_at
    return {
        "id": photo.id,
        "title": photo.title,
        "storage_url": photo.storage_url,
        "display_url": photo.display_url,
        "thumb_url": photo.thumb_url,
        "location": photo.location,
        "taken_at": f"{taken.year}. {taken.month}. {taken.day}." if taken else None,
        "camera": photo.camera,
        "lens": photo.lens,
        "aperture": photo.aperture,
        "shutter_speed": photo.shutter_speed,
        "iso": photo.iso,
        "ai_tags": photo.ai_tags or [],
        "color_palette": photo.color_palette or [],
        "width": photo.width,
        "height": photo.height,
    }


@router.get("/{photo_id}")
async def photo_detail(request: Request, photo: Photo = Depends(published_photo)):
    return templates.TemplateResponse(
        request, "photos/detail.html", {"photo": photo, "gallery_url": _gallery_url}
    )
