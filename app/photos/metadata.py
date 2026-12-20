"""카메라가 기록한 촬영 정보만 읽는다. 파일 수정 시각이나 현재 위치로 추측하지 않는다."""

import logging
import math
from collections import ChainMap
from datetime import datetime
from fractions import Fraction
from pathlib import Path
from typing import BinaryIO

from PIL import Image
from PIL.ExifTags import Base as Tag
from PIL.ExifTags import GPS, IFD
from pillow_heif import register_heif_opener

register_heif_opener()
logger = logging.getLogger(__name__)


def _text(value) -> str:
    if isinstance(value, bytes):
        value = value.decode(errors="replace")
    return value.strip(" \t\r\n\x00") if isinstance(value, str) else ""


def _number(value) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError, ArithmeticError):
        return None
    return number if math.isfinite(number) else None


def _coordinate(dms, reference, directions: str, limit: int) -> float | None:
    ref = _text(reference).upper()
    if (
        len(ref) != 1
        or ref not in directions
        or not isinstance(dms, (list, tuple))
        or len(dms) != 3
    ):
        return None
    degrees, minutes, seconds = map(_number, dms)
    if degrees is None or minutes is None or seconds is None:
        return None
    if degrees < 0 or not 0 <= minutes < 60 or not 0 <= seconds < 60:
        return None
    value = degrees + minutes / 60 + seconds / 3600
    if value > limit:
        return None
    return round(-value if ref == directions[1] else value, 6)


def _ifd(root: Image.Exif, key: IFD) -> dict:
    try:
        return root.get_ifd(key)
    except Exception:
        # 손상된 개별 디렉터리가 다른 촬영 정보까지 지우지 않도록 한다.
        logger.debug("EXIF 하위 디렉터리 읽기 실패 (%s)", key.name)
        return {}


def read_metadata(image: Image.Image) -> dict:
    try:
        root = image.getexif()
    except Exception:
        logger.debug("EXIF 헤더 읽기 실패")
        return {}

    # 일부 편집기는 촬영 정보를 하위 Exif IFD 대신 기본 IFD에 기록한다.
    tags = ChainMap(_ifd(root, IFD.Exif), root)
    result = {}
    for key in (Tag.DateTimeOriginal, Tag.DateTimeDigitized):
        try:
            taken_at = datetime.strptime(_text(tags.get(key)), "%Y:%m:%d %H:%M:%S")
        except ValueError:
            continue
        subseconds = _text(tags.get(Tag.SubsecTimeOriginal))
        if (
            key == Tag.DateTimeOriginal
            and subseconds.isascii()
            and subseconds.isdigit()
        ):
            taken_at = taken_at.replace(microsecond=int(subseconds[:6].ljust(6, "0")))
        result["taken_at"] = taken_at
        break

    make, model = _text(tags.get(Tag.Make)), _text(tags.get(Tag.Model))
    if make or model:
        result["camera"] = (
            model
            if model.casefold().startswith(make.casefold())
            else f"{make} {model}".strip()
        )
    if lens := _text(tags.get(Tag.LensModel)):
        result["lens"] = lens
    aperture = _number(tags.get(Tag.FNumber))
    if aperture and aperture > 0:
        result["aperture"] = f"{aperture:.1f}"
    exposure = _number(tags.get(Tag.ExposureTime))
    if exposure and exposure > 0:
        result["shutter_speed"] = str(Fraction(exposure).limit_denominator(1_000_000))
    focal_length = _number(tags.get(Tag.FocalLength))
    if focal_length and focal_length > 0:
        result["focal_length"] = f"{focal_length:.1f}mm"
    iso = tags.get(Tag.ISOSpeedRatings) or tags.get(Tag.ISOSpeed)
    if isinstance(iso, tuple) and iso:
        iso = iso[0]
    if isinstance(iso, int) and 0 < iso <= 2**31 - 1:
        result["iso"] = iso

    gps = _ifd(root, IFD.GPSInfo)
    lat = _coordinate(gps.get(GPS.GPSLatitude), gps.get(GPS.GPSLatitudeRef), "NS", 90)
    lon = _coordinate(
        gps.get(GPS.GPSLongitude), gps.get(GPS.GPSLongitudeRef), "EW", 180
    )
    # 위치가 가려진 사진에서 두 좌표가 모두 0인 경우가 있다. 한 축만 0이면 유효하다.
    if lat is not None and lon is not None and (lat, lon) != (0, 0):
        result.update(latitude=lat, longitude=lon)
    return result


def extract_exif(source: Path | BinaryIO) -> dict:
    try:
        with Image.open(source) as image:
            return read_metadata(image)
    except (OSError, ValueError, Image.DecompressionBombError):
        return {}
