"""기존 사진의 태그를 다시 생성할 때 사용할 작은 이미지 선택."""

from pathlib import Path
from tempfile import SpooledTemporaryFile

import httpx

from app.ai.tagger import generate_tags
from app.config import settings
from app.photos.images import thumbnail_name
from app.photos.models import Photo
from app.storage import public_base_url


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
