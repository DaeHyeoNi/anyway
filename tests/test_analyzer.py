"""EXIF 파싱 및 색상 팔레트 추출 테스트"""

from datetime import datetime
from pathlib import Path

import piexif
import pytest
from PIL import Image

from app.ai.analyzer import extract_color_palette, extract_exif


def _make_jpeg(tmp_path: Path, exif_dict: dict | None = None) -> Path:
    """테스트용 JPEG 파일 생성"""
    img = Image.new("RGB", (100, 100), color=(128, 64, 32))
    path = tmp_path / "test.jpg"
    if exif_dict:
        exif_bytes = piexif.dump(exif_dict)
        img.save(path, format="JPEG", exif=exif_bytes)
    else:
        img.save(path, format="JPEG")
    return path


def _base_exif() -> dict:
    return {"0th": {}, "Exif": {}, "GPS": {}, "1st": {}}


# ── ZeroDivisionError 방어 ───────────────────────────────────────────────────


def test_extract_exif_zero_fnumber_denominator(tmp_path):
    """fnumber 분모 0 → aperture 키 없이 정상 반환 (ZeroDivisionError 없음)"""
    exif_dict = _base_exif()
    exif_dict["Exif"][piexif.ExifIFD.FNumber] = (28, 0)
    path = _make_jpeg(tmp_path, exif_dict)

    result = extract_exif(path)

    assert "aperture" not in result


def test_extract_exif_zero_focal_length_denominator(tmp_path):
    """focal_length 분모 0 → focal_length 키 없이 정상 반환"""
    exif_dict = _base_exif()
    exif_dict["Exif"][piexif.ExifIFD.FocalLength] = (50, 0)
    path = _make_jpeg(tmp_path, exif_dict)

    result = extract_exif(path)

    assert "focal_length" not in result


# ── 정상 파싱 ────────────────────────────────────────────────────────────────


def test_extract_exif_valid_aperture(tmp_path):
    """fnumber (28, 10) → aperture '2.8'"""
    exif_dict = _base_exif()
    exif_dict["Exif"][piexif.ExifIFD.FNumber] = (28, 10)
    path = _make_jpeg(tmp_path, exif_dict)

    result = extract_exif(path)

    assert result["aperture"] == "2.8"


def test_extract_exif_valid_focal_length(tmp_path):
    """focal_length (500, 10) → focal_length '50.0mm'"""
    exif_dict = _base_exif()
    exif_dict["Exif"][piexif.ExifIFD.FocalLength] = (500, 10)
    path = _make_jpeg(tmp_path, exif_dict)

    result = extract_exif(path)

    assert result["focal_length"] == "50.0mm"


def test_extract_exif_no_exif_returns_empty_dict(tmp_path):
    """EXIF 없는 파일 → 빈 dict (예외 없음)"""
    path = _make_jpeg(tmp_path)

    result = extract_exif(path)

    assert isinstance(result, dict)


def test_extract_exif_nonexistent_file():
    """존재하지 않는 파일 → 빈 dict (예외 없음)"""
    result = extract_exif(Path("/nonexistent/file.jpg"))

    assert result == {}


@pytest.mark.parametrize("kind", ["JPEG", "PNG", "WEBP", "HEIF"])
def test_mobile_formats_keep_metadata(tmp_path, kind):
    tags = _base_exif()
    tags["0th"] = {
        piexif.ImageIFD.Make: b"Test",
        piexif.ImageIFD.Model: b"Test Phone",
    }
    tags["Exif"] = {
        piexif.ExifIFD.DateTimeOriginal: b"2024:02:29 12:59:58",
        piexif.ExifIFD.SubSecTimeOriginal: b"123",
        piexif.ExifIFD.ISOSpeedRatings: 200,
        piexif.ExifIFD.ExposureTime: (1, 125),
        piexif.ExifIFD.LensModel: b"Test lens",
    }
    tags["GPS"] = {
        piexif.GPSIFD.GPSLatitudeRef: b"N",
        piexif.GPSIFD.GPSLatitude: ((0, 1), (0, 1), (0, 1)),
        piexif.GPSIFD.GPSLongitudeRef: b"W",
        piexif.GPSIFD.GPSLongitude: ((20, 1), (30, 1), (0, 1)),
    }
    path = tmp_path / "unknown.bin"
    Image.new("RGB", (100, 100), "gold").save(path, format=kind, exif=piexif.dump(tags))
    expected = {
        "camera": "Test Phone",
        "taken_at": datetime(2024, 2, 29, 12, 59, 58, 123000),
        "lens": "Test lens",
        "shutter_speed": "1/125",
        "iso": 200,
        "latitude": 0.0,
        "longitude": -20.5,
    }
    assert extract_exif(path) == expected
    with path.open("rb") as stream:
        assert extract_exif(stream) == expected
        assert not stream.closed


@pytest.mark.parametrize(
    "ref, degrees, denominator",
    [(b"", 20, 1), (b"W", 20, 1), (b"S", 91, 1), (b"S", 20, 0), (b"N", 0, 1)],
)
def test_bad_or_redacted_coordinates_keep_other_fields(
    tmp_path, ref, degrees, denominator
):
    tags = _base_exif()
    tags["0th"] = {piexif.ImageIFD.Model: b"Camera"}
    tags["Exif"] = {
        piexif.ExifIFD.DateTimeOriginal: b"invalid",
        piexif.ExifIFD.ExposureTime: (1, 0),
        piexif.ExifIFD.ISOSpeedRatings: (100, 200),
    }
    tags["GPS"] = {
        piexif.GPSIFD.GPSLatitudeRef: ref,
        piexif.GPSIFD.GPSLatitude: ((degrees, denominator), (0, 1), (0, 1)),
        piexif.GPSIFD.GPSLongitudeRef: b"E",
        piexif.GPSIFD.GPSLongitude: ((0, 1), (0, 1), (0, 1)),
    }
    assert extract_exif(_make_jpeg(tmp_path, tags)) == {"camera": "Camera", "iso": 100}


# ── 색상 팔레트 ──────────────────────────────────────────────────────────────


def test_extract_color_palette_returns_hex_colors(tmp_path):
    """색상 팔레트: HEX 형식 문자열 반환"""
    from PIL import ImageDraw

    img = Image.new("RGB", (150, 150))
    draw = ImageDraw.Draw(img)
    draw.rectangle([0, 0, 50, 149], fill=(255, 0, 0))
    draw.rectangle([50, 0, 100, 149], fill=(0, 255, 0))
    draw.rectangle([100, 0, 149, 149], fill=(0, 0, 255))
    path = tmp_path / "multi.jpg"
    img.save(path, format="JPEG")

    colors = extract_color_palette(path, n=3)

    assert len(colors) >= 1
    for color in colors:
        assert color.startswith("#")
        assert len(color) == 7


def test_extract_color_palette_nonexistent_file():
    """존재하지 않는 파일 → 빈 리스트 (예외 없음)"""
    result = extract_color_palette(Path("/nonexistent/file.jpg"))

    assert result == []
