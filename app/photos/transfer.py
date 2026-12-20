"""로컬 파일 두 개와 DB의 URL을 한 쌍으로 R2에 이전한다."""

import logging
from pathlib import Path

from sqlalchemy import select, update

from app.database import AsyncSessionLocal
from app.photos.models import Photo
from app.storage import delete_file, upload_file

logger = logging.getLogger(__name__)


async def transfer_to_r2(
    photo_id: int, original: Path, thumbnail: Path, content_type: str
) -> bool:
    """두 URL이 같은 사진에 커밋된 경우에만 로컬 사본을 지워도 된다."""
    original_key = f"originals/{original.name}"
    thumb_key = f"thumbnails/{thumbnail.name}"
    uploaded = {}
    try:
        original_url = await upload_file(original_key, original, content_type)
        uploaded[original_key] = original_url
        thumb_url = await upload_file(thumb_key, thumbnail, "image/jpeg")
        uploaded[thumb_key] = thumb_url

        # SQLite가 삭제된 사진의 id를 다른 사진에 재사용할 수 있다.
        async with AsyncSessionLocal() as db:
            result = await db.execute(
                update(Photo)
                .where(Photo.id == photo_id, Photo.filename == original.name)
                .values(storage_url=original_url, thumb_url=thumb_url)
            )
            if result.rowcount == 1:
                await db.commit()
                return True
    except Exception as exc:
        logger.warning(
            "R2 이전 결과 확인 필요 (id=%d, %s)", photo_id, type(exc).__name__
        )

    if not uploaded:
        return False
    # 커밋 응답만 유실되거나 다른 이전 작업이 완료된 경우 사용 중인 객체를 지우지 않는다.
    try:
        async with AsyncSessionLocal() as db:
            current = (
                await db.execute(
                    select(Photo.storage_url, Photo.thumb_url).where(
                        Photo.id == photo_id, Photo.filename == original.name
                    )
                )
            ).first()
    except Exception:
        logger.exception("DB 확인 실패, 로컬과 R2 사본 모두 유지 (id=%d)", photo_id)
        return False
    if (
        current
        and len(uploaded) == 2
        and tuple(current) == (uploaded[original_key], uploaded[thumb_key])
    ):
        return True

    for key, url in uploaded.items():
        if current and url in current:
            continue
        try:
            await delete_file(key)
        except Exception:
            logger.exception("미완료 R2 객체 정리 실패 (id=%d)", photo_id)
    return False
