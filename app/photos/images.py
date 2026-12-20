"""업로드 파일 검사, 원본 보관 및 브라우저용 JPEG 생성."""

import logging
import shutil
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from io import BytesIO, SEEK_END
from pathlib import Path
from typing import BinaryIO
from urllib.parse import urlsplit

from PIL import Image, ImageOps, UnidentifiedImageError
from PIL.ExifTags import Base as Tag

from app.config import settings
from app.photos.metadata import read_metadata

logger = logging.getLogger(__name__)

FORMATS = {
    "JPEG": (".jpg", "image/jpeg"),
    "MPO": (".jpg", "image/jpeg"),
    "PNG": (".png", "image/png"),
    "WEBP": (".webp", "image/webp"),
    "HEIF": (".heic", "image/heic"),
}


class InvalidPhoto(ValueError):
    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.status_code = status_code


@dataclass(frozen=True)
class PreparedImage:
    original: Path
    thumbnail: Path
    content_type: str
    file_size: int
    width: int
    height: int
    metadata: dict

    def remove_local(self):
        for path in (self.original, self.thumbnail):
            try:
                path.unlink(missing_ok=True)
            except OSError:
                logger.exception("로컬 사진 정리 실패")


def thumbnail_name(filename: str, thumb_url: str | None) -> str:
    # 기존 썸네일은 PNG·HEIC 원본의 확장자를 그대로 썼다.
    jpeg_name = Path(filename).with_suffix(".jpg").name
    if Path(urlsplit(thumb_url or "").path).name == jpeg_name:
        return jpeg_name
    return filename


@contextmanager
def open_photo(stream: BinaryIO):
    size = stream.seek(0, SEEK_END)
    stream.seek(0)
    if not size:
        raise InvalidPhoto("빈 파일입니다.")
    if size > settings.max_upload_bytes:
        raise InvalidPhoto("파일 용량이 제한을 초과합니다.", 413)
    try:
        # MPO 파일은 Pillow의 JPEG 리더가 여는 다중 이미지 형식이다.
        with Image.open(stream, formats=("JPEG", "PNG", "WEBP", "HEIF")) as image:
            if image.format not in FORMATS:
                raise InvalidPhoto("지원하지 않는 사진 형식입니다.", 415)
            if image.width * image.height > settings.max_photo_pixels:
                raise InvalidPhoto("사진의 해상도가 너무 높습니다.", 413)
            yield image, size
    except InvalidPhoto:
        raise
    except Image.DecompressionBombError as exc:
        raise InvalidPhoto("사진의 해상도가 너무 높습니다.", 413) from exc
    except UnidentifiedImageError as exc:
        raise InvalidPhoto(
            "JPEG, PNG, WebP 또는 HEIC 사진을 선택해 주세요.", 415
        ) from exc
    except (OSError, ValueError, SyntaxError, EOFError) as exc:
        raise InvalidPhoto("사진이 손상되었거나 끝까지 읽을 수 없습니다.") from exc


def preview_metadata(stream: BinaryIO) -> dict:
    with open_photo(stream) as (image, _):
        return read_metadata(image)


def _thumbnail(image: Image.Image) -> bytes:
    # 먼저 축소해 회전과 투명도 합성에 필요한 메모리를 제한한다.
    image.thumbnail(settings.thumb_size, Image.Resampling.LANCZOS)
    thumb = ImageOps.exif_transpose(image)
    if thumb.has_transparency_data:
        rgba = thumb.convert("RGBA")
        thumb = Image.new("RGB", rgba.size, "white")
        thumb.paste(rgba, mask=rgba.getchannel("A"))
    else:
        thumb = thumb.convert("RGB")
    thumb.info.clear()
    data = BytesIO()
    thumb.save(data, format="JPEG", quality=85, optimize=True)
    return data.getvalue()


def prepare_image(stream: BinaryIO) -> PreparedImage:
    with open_photo(stream) as (image, size):
        suffix, content_type = FORMATS[image.format]
        width, height = image.size
        metadata = read_metadata(image)
        if image.getexif().get(Tag.Orientation) in (5, 6, 7, 8):
            width, height = height, width
        thumb = _thumbnail(image)

    root = Path(settings.storage_path)
    stem = uuid.uuid4().hex
    files = PreparedImage(
        original=root / "originals" / f"{stem}{suffix}",
        thumbnail=root / "thumbnails" / f"{stem}.jpg",
        content_type=content_type,
        file_size=size,
        width=width,
        height=height,
        metadata=metadata,
    )
    files.original.parent.mkdir(parents=True, exist_ok=True)
    files.thumbnail.parent.mkdir(parents=True, exist_ok=True)
    created = []
    try:
        stream.seek(0)
        with files.original.open("xb") as output:
            created.append(files.original)
            shutil.copyfileobj(stream, output, length=1024 * 1024)
        with files.thumbnail.open("xb") as output:
            created.append(files.thumbnail)
            output.write(thumb)
    except Exception:
        for path in created:
            path.unlink(missing_ok=True)
        raise
    return files
