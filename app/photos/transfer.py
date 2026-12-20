"""로컬 파일 두 개와 DB의 URL을 한 쌍으로 R2에 이전한다."""

import logging
from pathlib import Path

from sqlalchemy import update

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
    uploaded = []
    try:
        original_url = await upload_file(original_key, original, content_type)
        uploaded.append(original_key)
        thumb_url = await upload_file(thumb_key, thumbnail, "image/jpeg")
        uploaded.append(thumb_key)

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
    except Exception:
        logger.exception("R2 이전 실패, 로컬 사진 유지 (id=%d)", photo_id)

    for key in uploaded:
        try:
            await delete_file(key)
        except Exception:
            logger.exception("미완료 R2 객체 정리 실패 (id=%d)", photo_id)
    return False
