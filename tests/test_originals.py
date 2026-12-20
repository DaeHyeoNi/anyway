"""휴대폰에서 위치가 가려진 사본과 위치가 있는 원본 전달을 비교한다."""

import zipfile
from io import BytesIO
from pathlib import Path
from unittest.mock import AsyncMock

import piexif
import pytest
from PIL import Image
from sqlalchemy import select

from app.config import settings
from app.photos.models import Photo


def photo_bytes(kind="JPEG", *, redacted=False):
    buf = BytesIO()
    exif = piexif.dump(
        {
            "0th": {piexif.ImageIFD.Model: b"Phone"},
            "Exif": {piexif.ExifIFD.DateTimeOriginal: b"2025:07:01 12:34:56"},
            "GPS": {
                piexif.GPSIFD.GPSLatitudeRef: b"N" if not redacted else b"",
                piexif.GPSIFD.GPSLatitude: ((0, 1), (0, 1), (0, 1)),
                piexif.GPSIFD.GPSLongitudeRef: b"E" if not redacted else b"",
                piexif.GPSIFD.GPSLongitude: ((10, 1), (30, 1), (0, 1)),
            },
        }
    )
    Image.new("RGB", (80, 80), "tomato").save(buf, format=kind, exif=exif)
    return buf.getvalue()


def archive(files: dict[str, bytes], method=zipfile.ZIP_DEFLATED):
    buf = BytesIO()
    with zipfile.ZipFile(buf, "w", compression=method) as z:
        for name, payload in files.items():
            z.writestr(name, payload)
    return buf.getvalue()


@pytest.mark.parametrize("kind", ["JPEG", "HEIF"])
@pytest.mark.parametrize("method", [zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED])
async def test_gps_and_image_bytes_survive_archive(
    admin, database, monkeypatch, kind, method
):
    lookup = AsyncMock(return_value=None)
    monkeypatch.setattr("app.admin.uploads.reverse_geocode", lookup)
    monkeypatch.setattr("app.photos.uploads.reverse_geocode", lookup)
    raw = photo_bytes(kind)
    data = archive({"DCIM/원본.jpg": raw, "__MACOSX/._원본.jpg": b"ignored"}, method)
    file = ("original.zip", data, "application/zip")

    preview = await admin.post("/manage/photos/exif", files={"file": file})
    assert preview.json()["has_gps"]
    assert preview.json()["location"] == ""
    response = await admin.post(
        "/manage/photos/upload",
        files={"files": file},
        headers={"Accept": "application/json"},
    )
    assert response.status_code == 201
    assert response.json()["results"][0]["has_gps"]
    async with database() as db:
        photo = (await db.scalars(select(Photo))).one()
    assert (photo.latitude, photo.longitude) == (0, 10.5)
    assert photo.camera == "Phone" and photo.taken_at.hour == 12
    assert photo.file_size == len(raw)
    assert photo.filename.endswith(".heic" if kind == "HEIF" else ".jpg")
    assert (await admin.get(photo.storage_url)).content == raw
    assert not list(Path(settings.storage_path).rglob("*.zip"))


async def test_geocoding_timeout_does_not_hide_gps(admin, monkeypatch):
    monkeypatch.setattr(
        "app.admin.uploads.reverse_geocode", AsyncMock(side_effect=TimeoutError)
    )
    response = await admin.post(
        "/manage/photos/exif", files={"file": ("raw.jpg", photo_bytes())}
    )
    assert response.status_code == 200
    assert response.json()["has_gps"]
    assert not response.json()["location"]


async def test_missing_reference_is_reported_even_when_other_exif_is_available(
    admin, monkeypatch
):
    lookup = AsyncMock()
    monkeypatch.setattr("app.admin.uploads.reverse_geocode", lookup)
    redacted = photo_bytes(redacted=True)
    for file in (redacted, archive({"photo.jpg": redacted})):
        preview = await admin.post(
            "/manage/photos/exif", files={"file": ("test", file)}
        )
        assert preview.json()["has_metadata"]
        assert not preview.json()["has_gps"]
        assert preview.json()["camera"] == "Phone"
        assert preview.json()["taken_at"] == "2025-07-01"
    lookup.assert_not_awaited()


@pytest.mark.parametrize(
    "payload",
    [
        b"PK\x03\x04broken",
        archive({"a.jpg": b"one", "b.jpg": b"two"}),
        archive({"folder/": b""}),
        archive({"a.jpg": b"not a picture"}),
        archive({"a.zip": archive({"b.jpg": b"nested"})}),
        archive({"a.jpg": b"0" * 10_000}),
    ],
)
async def test_bad_or_oversize_archive_is_rejected(
    admin, database, monkeypatch, payload
):
    monkeypatch.setattr(settings, "max_upload_bytes", 1024)
    for path, field in (("exif", "file"), ("upload", "files")):
        response = await admin.post(
            f"/manage/photos/{path}",
            files={field: ("a.zip", payload, "application/zip")},
            headers={"Accept": "application/json"},
        )
        assert response.status_code in (400, 413, 415, 422)
    async with database() as db:
        assert (await db.scalars(select(Photo))).first() is None
