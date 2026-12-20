"""사진 저장과 재시도 가능한 후처리의 경계를 분리한다."""

import asyncio
import logging
from typing import BinaryIO
from uuid import UUID, uuid4

from sqlalchemy import JSON, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from app.ai.analyzer import extract_color_palette
from app.ai.tagger import generate_tags
from app.database import AsyncSessionLocal
from app.photos.geocoding import reverse_geocode
from app.photos.images import FORMATS, PreparedImage, prepare_image, upload_stem
from app.photos.models import Photo
from app.photos.transfer import transfer_to_r2
from app.photos.validation import InvalidPhoto, coordinates, with_date
from app.storage import is_r2_enabled

logger = logging.getLogger(__name__)

# 여러 요청이 동시에 들어와도 대형 사진 디코딩이 메모리를 모두 차지하지 않도록 한다.
_decode_slots = asyncio.Semaphore(2)
_saving: set[str] = set()


async def create_photo_from_upload(
    stream: BinaryIO, db: AsyncSession, fields: dict, request_id: UUID | None = None
) -> tuple[Photo, PreparedImage | None]:
    if request_id is None:
        return await _save(stream, db, fields, uuid4().hex)

    stem = await run_in_threadpool(upload_stem, stream, request_id)
    if stem in _saving:
        raise InvalidPhoto("아직 저장 중입니다. 잠시 후 다시 시도해 주세요.", 409)
    _saving.add(stem)
    try:
        # 응답만 유실됐다면 기존 사진을 반환하고 R2·AI 작업도 반복하지 않는다.
        names = {stem + extension for extension, _ in FORMATS.values()}
        previous = await db.scalar(select(Photo).where(Photo.filename.in_(names)))
        if previous is not None:
            return previous, None
        return await _save(stream, db, fields, stem)
    finally:
        _saving.discard(stem)


async def _save(
    stream: BinaryIO, db: AsyncSession, fields: dict, stem: str
) -> tuple[Photo, PreparedImage]:
    manual = coordinates(fields.get("latitude", ""), fields.get("longitude", ""))
    async with _decode_slots:
        files = await run_in_threadpool(prepare_image, stream, stem)

    photo = None
    try:
        metadata = files.metadata.copy()
        if manual:
            metadata.update(latitude=manual[0], longitude=manual[1])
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
    except BaseException as exc:
        await db.rollback()
        if photo is not None:
            # 커밋 이후 응답만 끊길 수 있다. 결과가 불확실할 때는 보관을 우선한다.
            async with AsyncSessionLocal() as check:
                saved = await check.scalar(
                    select(Photo).where(Photo.filename == files.original.name)
                )
            if saved is not None:
                if not isinstance(exc, Exception):
                    raise
                logger.warning("사진 저장을 DB에서 재확인함 (id=%d)", saved.id)
                return saved, files
        files.remove_local()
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
    # 새 업로드의 초기 상태만 채운다. 관리자가 명시적으로 비운 []도 보존한다.
    pending = (
        Photo.id == photo_id,
        Photo.filename == files.original.name,
        or_(Photo.ai_tags.is_(None), Photo.ai_tags == JSON.NULL),
    )
    async with AsyncSessionLocal() as db:
        if await db.scalar(select(Photo.id).where(*pending)) is None:
            return
    tags = await generate_tags(files.thumbnail)
    if tags:
        async with AsyncSessionLocal() as db:
            await db.execute(update(Photo).where(*pending).values(ai_tags=tags))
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
