"""사진 태그의 조건부 저장과 재생성에 사용할 작은 이미지 선택."""

import json
from pathlib import Path
from tempfile import SpooledTemporaryFile

import httpx
from sqlalchemy import String, cast, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.exc import StaleDataError

from app.ai.tagger import generate_tags
from app.config import settings
from app.photos.images import thumbnail_name
from app.photos.models import Photo
from app.storage import public_base_url


def check_tag_snapshot(value: str | None, photo: Photo) -> None:
    """이전 편집 화면의 태그가 이미 바뀌었다면 외부 요청도 보내지 않는다."""
    if value is None:
        return
    try:
        if json.loads(value) == photo.ai_tags:
            return
    except (ValueError, RecursionError):
        pass
    raise StaleDataError("태그가 변경되었습니다.")


async def save_tags(db: AsyncSession, photo: Photo, tags: list[str]) -> None:
    """읽었던 태그와 DB 값이 같을 때만 저장한다. 빈 배열은 수동 삭제를 의미한다."""
    target = (Photo.id == photo.id, Photo.filename == photo.filename)
    # 기존 DB의 JSON 공백이나 유니코드 표기가 달라도 원래 문자열로 비교한다.
    column = cast(Photo.ai_tags, String)
    raw = await db.scalar(select(column).where(*target))
    if (json.loads(raw) if raw is not None else None) != photo.ai_tags:
        raise StaleDataError("태그가 변경되었습니다.")
    updated = await db.execute(
        update(Photo)
        .where(*target, column == raw)
        .values(ai_tags=tags)
        .execution_options(synchronize_session="fetch")
    )
    if updated.rowcount != 1:
        raise StaleDataError("사진 또는 태그가 변경되었습니다.")
    await db.commit()


async def tags_for_photo(photo: Photo) -> list[str]:
    if not settings.gemini_api_key:
        return []

    storage = Path(settings.storage_path)
    thumb = thumbnail_name(photo.filename, photo.thumb_url)
    for path in (
        storage / "thumbnails" / thumb,
        storage / "originals" / photo.filename,
    ):
        if path.is_file():
            return await generate_tags(path)

    public = public_base_url()
    if not public:
        return []
    # R2로 이전한 사진은 설정된 저장소의 썸네일을 먼저 요청한다.
    async with httpx.AsyncClient(timeout=15) as client:
        for url in dict.fromkeys((photo.thumb_url, photo.storage_url)):
            if not url or not url.startswith(public + "/"):
                continue
            async with client.stream("GET", url) as response:
                if response.status_code == 404:
                    continue
                response.raise_for_status()
                with SpooledTemporaryFile(max_size=1024 * 1024) as image:
                    async for chunk in response.aiter_bytes():
                        if image.tell() + len(chunk) > settings.max_upload_bytes:
                            raise ValueError("사진 용량 초과")
                        image.write(chunk)
                    image.seek(0)
                    return await generate_tags(image)
    return []
