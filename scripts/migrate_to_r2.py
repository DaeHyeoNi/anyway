"""로컬에 남은 사진을 R2에 복사한다. 실행 후에도 로컬 파일은 보존한다.

사용법: uv run python scripts/migrate_to_r2.py
"""

import asyncio
import sys
from pathlib import Path

from sqlalchemy import select

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


async def migrate() -> int:
    from app.config import settings
    from app.database import AsyncSessionLocal
    from app.photos.images import FORMATS, open_photo, thumbnail_name
    from app.photos.models import Photo
    from app.photos.transfer import transfer_to_r2
    from app.storage import is_r2_enabled

    if not is_r2_enabled():
        print("R2 연결 설정과 R2_PUBLIC_URL을 확인해 주세요.")
        return 1

    async with AsyncSessionLocal() as db:
        photos = list(
            await db.scalars(
                select(Photo).where(Photo.storage_url.startswith("/storage/"))
            )
        )

    root = Path(settings.storage_path)
    successes = 0
    for photo in photos:
        original = root / "originals" / photo.filename
        thumb = root / "thumbnails" / thumbnail_name(photo.filename, photo.thumb_url)
        if not original.is_file() or not thumb.is_file():
            print(f"[보류] 사진 {photo.id} 원본 또는 썸네일 없음")
            continue
        try:
            with original.open("rb") as stream, open_photo(stream) as (image, _):
                content_type = FORMATS[image.format][1]
        except (OSError, ValueError):
            print(f"[보류] 사진 {photo.id} 파일 확인 필요")
            continue
        if await transfer_to_r2(photo.id, original, thumb, content_type):
            successes += 1

    print(f"대상 {len(photos)}장 중 {successes}장 이전 완료. 로컬 파일은 보존했습니다.")
    return int(successes != len(photos))


if __name__ == "__main__":
    sys.exit(asyncio.run(migrate()))
