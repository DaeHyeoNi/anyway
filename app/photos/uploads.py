"""사진 저장과 재시도 가능한 후처리의 경계를 분리한다."""

import asyncio
import logging
from datetime import date, datetime, time
from typing import BinaryIO

from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from app.ai.analyzer import extract_color_palette, reverse_geocode
from app.ai.tagger import generate_tags
from app.database import AsyncSessionLocal
from app.photos.images import InvalidPhoto, PreparedImage, prepare_image
from app.photos.models import Photo
from app.photos.transfer import transfer_to_r2
from app.storage import is_r2_enabled

logger = logging.getLogger(__name__)

# 여러 요청이 동시에 들어와도 대형 사진 디코딩이 메모리를 모두 차지하지 않도록 한다.
_decode_slots = asyncio.Semaphore(2)


def with_date(value: str, original: datetime | None) -> datetime:
    """날짜만 입력하는 폼에서 EXIF의 시·분·초를 보존한다."""
    try:
        day = date.fromisoformat(value)
    except ValueError as exc:
        raise InvalidPhoto("촬영일을 확인해 주세요.", 422) from exc
    return datetime.combine(day, original.time() if original else time.min)


async def create_photo_from_upload(
    stream: BinaryIO, db: AsyncSession, fields: dict
) -> tuple[Photo, PreparedImage]:
    async with _decode_slots:
        files = await run_in_threadpool(prepare_image, stream)

    try:
        metadata = files.metadata.copy()
        if fields.get("camera"):
            metadata["camera"] = fields["camera"]
        if fields.get("taken_at"):
            metadata["taken_at"] = with_date(
                fields["taken_at"], metadata.get("taken_at")
            )
        photo = Photo(
            filename=files.original.name,
            storage_url=f"/storage/originals/{files.original.name}",
            thumb_url=f"/storage/thumbnails/{files.thumbnail.name}",
            width=files.width,
            height=files.height,
            file_size=files.file_size,
            title=fields.get("title") or None,
            description=fields.get("description") or None,
            location=fields.get("location") or None,
            is_published=True,
            **metadata,
        )
        db.add(photo)
        # 세션은 expire_on_commit=False다. 커밋 뒤에는 실패할 수 있는 재조회가 필요 없다.
        await db.commit()
    except BaseException:
        files.remove_local()
        await db.rollback()
        raise
    return photo, files


async def _add_metadata(photo_id: int, files: PreparedImage) -> None:
    palette = await asyncio.to_thread(extract_color_palette, files.thumbnail)
    async with AsyncSessionLocal() as db:
        photo = await db.get(Photo, photo_id)
        if not photo or photo.filename != files.original.name:
            return
        photo.color_palette = palette or None
        coordinates = photo.latitude, photo.longitude
        needs_location = not photo.location and None not in coordinates
        await db.commit()

    if needs_location:
        # 네트워크 요청 중에는 DB 연결을 잡아 두지 않는다.
        location = await reverse_geocode(*coordinates)
        if location:
            async with AsyncSessionLocal() as db:
                photo = await db.get(Photo, photo_id)
                if (
                    photo
                    and photo.filename == files.original.name
                    and not photo.location
                    and (photo.latitude, photo.longitude) == coordinates
                ):
                    photo.location = location
                    await db.commit()


async def _add_tags(photo_id: int, files: PreparedImage) -> None:
    tags = await generate_tags(files.thumbnail)
    if tags:
        async with AsyncSessionLocal() as db:
            photo = await db.get(Photo, photo_id)
            if photo and photo.filename == files.original.name and not photo.ai_tags:
                photo.ai_tags = tags
                await db.commit()


async def process_photo_pipeline(photo_id: int, files: PreparedImage) -> None:
    try:
        await _add_metadata(photo_id, files)
    except Exception:
        logger.exception("사진 정보 처리 실패 (id=%d)", photo_id)
    try:
        await _add_tags(photo_id, files)
    except Exception:
        logger.exception("AI 태깅 실패 (id=%d)", photo_id)

    if is_r2_enabled() and await transfer_to_r2(
        photo_id, files.original, files.thumbnail, files.content_type
    ):
        files.remove_local()
