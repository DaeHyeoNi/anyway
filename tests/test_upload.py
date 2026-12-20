"""관리자 업로드는 요청 종료 시점에 읽을 수 있는 원본과 썸네일을 보장한다."""

from datetime import datetime
from io import BytesIO
from unittest.mock import AsyncMock
from uuid import uuid4

import piexif
import pytest
from PIL import Image
from sqlalchemy import select

from app.config import settings
from app.photos.models import Photo

UPLOAD = "/manage/photos/upload"
PREVIEW = "/manage/photos/exif"


def image_bytes(kind="JPEG", mode="RGB", *, with_exif=False):
    image = Image.new(mode, (96, 48))
    buf = BytesIO()
    options = {}
    if with_exif:
        options["exif"] = piexif.dump(
            {
                "0th": {
                    piexif.ImageIFD.Model: b"Test phone",
                    piexif.ImageIFD.Orientation: 6,
                },
                "Exif": {piexif.ExifIFD.DateTimeOriginal: b"2024:02:29 12:34:56"},
            }
        )
    image.save(buf, format=kind, **options)
    return buf.getvalue()


async def photos(database):
    async with database() as db:
        return list(await db.scalars(select(Photo).order_by(Photo.id)))


@pytest.mark.parametrize(
    "kind,mode,suffix,mime",
    [
        ("JPEG", "RGB", ".jpg", "image/jpeg"),
        ("PNG", "RGBA", ".png", "image/png"),
        ("PNG", "P", ".png", "image/png"),
        ("WEBP", "RGBA", ".webp", "image/webp"),
        ("HEIF", "RGB", ".heic", "image/heic"),
    ],
)
async def test_uploaded_content_determines_type(
    admin, database, kind, mode, suffix, mime
):
    data = image_bytes(kind, mode)
    response = await admin.post(
        UPLOAD, files={"files": ("사진.txt", data, "application/octet-stream")}
    )
    assert response.status_code == 200
    (photo,) = await photos(database)
    assert photo.filename.endswith(suffix)
    assert photo.file_size == len(data)
    assert photo.thumb_url.endswith(".jpg")
    original = await admin.get(photo.storage_url)
    assert original.headers["content-type"] == mime
    assert original.content == data
    detail = await admin.get(f"/photos/{photo.id}/data")
    displayed = photo.thumb_url if kind == "HEIF" else photo.storage_url
    assert detail.json()["display_url"] == displayed
    assert f'src="{displayed}"' in (await admin.get(f"/photos/{photo.id}")).text
    thumb = await admin.get(photo.thumb_url)
    assert thumb.headers["content-type"] == "image/jpeg"
    with Image.open(BytesIO(thumb.content)) as preview:
        assert preview.size == (96, 48)
        assert preview.mode == "RGB"
        assert not preview.getexif()
        if mode == "RGBA":
            assert preview.getpixel((0, 0)) == (255, 255, 255)

    assert (await admin.post(f"/manage/photos/{photo.id}/delete")).status_code == 302
    assert (await admin.get(photo.storage_url)).status_code == 404
    assert (await admin.get(photo.thumb_url)).status_code == 404


async def test_corrupt_upload_cannot_poison_next_file(admin, database):
    data = image_bytes()
    response = await admin.post(
        UPLOAD,
        files=[
            ("files", ("empty.jpg", b"", "image/jpeg")),
            ("files", ("broken.jpg", data[:-15], "image/jpeg")),
            ("files", ("wrong.jpg", b"not a photo", "image/jpeg")),
            ("files", ("valid", data, "application/octet-stream")),
        ],
    )
    assert response.status_code == 200
    assert "1장 업로드 완료" in response.text
    for filename in ("empty.jpg", "broken.jpg", "wrong.jpg"):
        assert filename in response.text
    assert len(await photos(database)) == 1


async def test_preview_and_override_preserve_original_time(admin, database):
    data = image_bytes(with_exif=True)
    preview = await admin.post(PREVIEW, files={"file": ("photo", data)})
    assert preview.json()["camera"] == "Test phone"
    assert preview.json()["taken_at"] == "2024-02-29"
    assert await photos(database) == []

    response = await admin.post(
        UPLOAD,
        files={"files": ("photo", data)},
        data={"camera": "Manual", "taken_at": preview.json()["taken_at"]},
    )
    assert response.status_code == 200
    (photo,) = await photos(database)
    assert photo.taken_at == datetime(2024, 2, 29, 12, 34, 56)
    assert photo.camera == "Manual"
    assert (photo.width, photo.height) == (48, 96)
    assert (await admin.get(photo.storage_url)).content == data


async def test_failure_to_commit_removes_both_files_and_allows_next(
    admin, database, tmp_path, monkeypatch
):
    from sqlalchemy.ext.asyncio import AsyncSession

    monkeypatch.setattr(settings, "storage_path", str(tmp_path))
    commit = AsyncSession.commit
    attempts = 0

    async def fail_once(db):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise OSError("internal details")
        return await commit(db)

    monkeypatch.setattr(AsyncSession, "commit", fail_once)
    response = await admin.post(
        UPLOAD,
        files=[
            ("files", ("first.jpg", image_bytes())),
            ("files", ("next.jpg", image_bytes())),
        ],
    )
    assert "internal details" not in response.text
    assert "first.jpg" in response.text and "1장 업로드 완료" in response.text
    (photo,) = await photos(database)
    for folder in ["originals", "thumbnails"]:
        assert list((tmp_path / folder).iterdir()) == [
            tmp_path / folder / photo.filename
        ]


@pytest.mark.parametrize("endpoint,field", [(UPLOAD, "files"), (PREVIEW, "file")])
@pytest.mark.parametrize("limit", ["max_upload_bytes", "max_photo_pixels"])
async def test_image_limits_are_shared_by_preview_and_save(
    admin, database, monkeypatch, endpoint, field, limit
):
    monkeypatch.setattr(settings, limit, 10)
    response = await admin.post(
        endpoint,
        files={field: ("large.jpg", image_bytes())},
        headers={"Accept": "application/json"},
    )
    assert response.status_code == 413
    assert await photos(database) == []


async def test_json_batch_preserves_file_order_and_per_file_exif(admin, database):
    result = await admin.post(
        UPLOAD,
        headers={"Accept": "application/json"},
        files=[
            ("files", ("photo.jpg", image_bytes(with_exif=True))),
            ("files", ("photo.jpg", b"no")),
            ("files", ("photo.jpg", image_bytes())),
        ],
    )
    assert result.json()["uploaded"] == 2
    items = result.json()["results"]
    assert [item["status"] for item in items] == [201, 415, 201]
    first, second = await photos(database)
    assert (first.id, second.id) == (items[0]["id"], items[2]["id"])
    assert first.camera == "Test phone" and first.taken_at
    assert second.camera is None and second.taken_at is None
    assert first.filename != second.filename


async def test_files_are_ready_before_background_work(admin, database, monkeypatch):
    pipeline = AsyncMock()
    monkeypatch.setattr("app.admin.uploads.process_photo_pipeline", pipeline)
    response = await admin.post(
        UPLOAD, files={"files": ("a.jpg", image_bytes(with_exif=True))}
    )
    assert response.status_code == 200
    (photo,) = await photos(database)
    assert photo.camera == "Test phone"
    assert (await admin.get(photo.storage_url)).status_code == 200
    assert (await admin.get(photo.thumb_url)).status_code == 200
    pipeline.assert_awaited_once()


async def test_invalid_date_never_creates_a_photo(admin, database):
    response = await admin.post(
        UPLOAD,
        headers={"Accept": "application/json"},
        files={"files": ("ok.jpg", image_bytes())},
        data={"taken_at": "2025-02-30"},
    )
    assert response.status_code == 422
    assert response.json()["uploaded"] == 0
    assert await photos(database) == []


@pytest.mark.parametrize("endpoint,field", [(UPLOAD, "files"), (PREVIEW, "file")])
async def test_anonymous_upload_rejected(client, database, endpoint, field):
    response = await client.post(endpoint, files={field: ("photo.jpg", image_bytes())})
    assert response.status_code == 302
    assert response.headers["location"] == "/manage/login"
    assert await photos(database) == []


async def test_manual_position_round_trip_without_gps(admin, database):
    fields = {"location": "Equator", "latitude": "0", "longitude": "20"}
    await admin.post(
        UPLOAD, files={"files": ("a.jpg", image_bytes(with_exif=True))}, data=fields
    )
    (photo,) = await photos(database)
    assert (photo.latitude, photo.longitude) == (0, 20)
    assert 'id="map"' in (await admin.get(f"/photos/{photo.id}")).text
    url = f"/manage/photos/{photo.id}/edit"
    assert 'value="0.0"' in (await admin.get(url)).text
    response = await admin.post(
        url,
        data={
            **fields,
            "title": "Title",
            "taken_at": "2024-02-29",
            "is_published": "on",
        },
    )
    assert response.status_code == 200
    (updated,) = await photos(database)
    assert updated.taken_at == datetime(2024, 2, 29, 12, 34, 56)
    assert (updated.latitude, updated.longitude) == (0, 20)


@pytest.mark.parametrize(
    "fields",
    [
        {"latitude": "10"},
        {"longitude": "0"},
        {"latitude": "NaN", "longitude": "0"},
        {"latitude": "91", "longitude": "12"},
        {"latitude": "0", "longitude": "-181"},
        {"taken_at": "2025-02-30"},
    ],
)
async def test_invalid_fields_do_not_create_or_change_records(admin, database, fields):
    response = await admin.post(
        UPLOAD,
        files={"files": ("a.jpg", image_bytes())},
        data=fields,
        headers={"Accept": "application/json"},
    )
    assert response.status_code == 422
    assert await photos(database) == []
    await admin.post(
        UPLOAD, files={"files": ("a.jpg", image_bytes())}, data={"title": "Before"}
    )
    (photo,) = await photos(database)
    response = await admin.post(
        f"/manage/photos/{photo.id}/edit",
        data={**fields, "title": "Changed", "description": "Draft"},
    )
    assert response.status_code == 422
    assert "Changed" in response.text and "Draft" in response.text
    (original,) = await photos(database)
    assert original.title == "Before"


async def test_edit_deleted_photo_returns_to_admin_list(admin):
    response = await admin.post("/manage/photos/5/edit", data={"title": "Deleted"})
    assert response.status_code == 303
    assert response.headers["location"] == "/manage/photos"


async def test_retry_uses_same_record_only_for_same_selection_and_bytes(
    admin, database, monkeypatch
):
    pipeline = AsyncMock()
    monkeypatch.setattr("app.admin.uploads.process_photo_pipeline", pipeline)
    selection = uuid4().hex

    async def send(key, payload):
        return await admin.post(
            UPLOAD,
            files={"files": ("sample.jpg", payload)},
            data={"upload_id": key},
            headers={"Accept": "application/json"},
        )

    first = await send(selection, image_bytes())
    repeated = await send(selection, image_bytes())
    assert first.status_code == 201 and repeated.status_code == 200
    assert first.json()["results"][0]["id"] == repeated.json()["results"][0]["id"]
    pipeline.assert_awaited_once()
    assert (await send(uuid4().hex, image_bytes())).status_code == 201
    assert (await send(selection, image_bytes(with_exif=True))).status_code == 201
    assert len(await photos(database)) == 3


async def test_lost_commit_acknowledgement_preserves_saved_files_and_retry(
    admin, database, monkeypatch
):
    from sqlalchemy.ext.asyncio import AsyncSession

    commit = AsyncSession.commit
    pipeline = AsyncMock()
    monkeypatch.setattr("app.admin.uploads.process_photo_pipeline", pipeline)

    async def commit_then_fail(db):
        await commit(db)
        raise OSError("commit result lost")

    monkeypatch.setattr(AsyncSession, "commit", commit_then_fail)
    fields = {"upload_id": uuid4().hex}
    raw = image_bytes()
    for status in (201, 200):
        result = await admin.post(
            UPLOAD,
            files={"files": ("photo.jpg", raw)},
            data=fields,
            headers={"Accept": "application/json"},
        )
        (saved,) = await photos(database)
        assert (await admin.get(saved.storage_url)).content == raw
        assert (await admin.get(saved.thumb_url)).status_code == 200
        assert result.status_code == status
    pipeline.assert_awaited_once()
