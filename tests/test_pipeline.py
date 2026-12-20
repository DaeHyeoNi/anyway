"""사진 저장 후 외부 서비스 실패가 로컬 파일에 미치는 영향을 검증한다."""

from io import BytesIO
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
from PIL import Image
from sqlalchemy import select

from app.config import settings
from app.photos.models import Photo
from app.photos.transfer import transfer_to_r2


@pytest.fixture
def r2(monkeypatch):
    for name in ("endpoint", "access_key", "secret_key", "bucket"):
        monkeypatch.setattr(settings, f"r2_{name}", "test-only")
    monkeypatch.setattr(settings, "r2_public_url", "https://media.example.org")
    client = MagicMock()
    monkeypatch.setattr("app.storage._get_client", lambda: client)
    return client


def jpeg():
    stream = BytesIO()
    Image.new("RGB", (40, 20), "teal").save(stream, format="JPEG")
    return stream.getvalue()


async def post_photo(admin, database):
    response = await admin.post(
        "/manage/photos/upload", files={"files": ("test.jpg", jpeg(), "image/jpeg")}
    )
    assert response.status_code == 200
    async with database() as db:
        return (await db.scalars(select(Photo))).one()


def local_files(photo):
    root = Path(settings.storage_path)
    return root / "originals" / photo.filename, root / "thumbnails" / photo.filename


@pytest.mark.parametrize("failed_upload", [1, 2])
async def test_r2_failure_keeps_files_and_local_urls(
    admin, database, r2, failed_upload
):
    r2.put_object.side_effect = [None] * (failed_upload - 1) + [OSError("offline")]
    photo = await post_photo(admin, database)

    assert r2.put_object.call_count == failed_upload
    assert photo.storage_url == f"/storage/originals/{photo.filename}"
    assert photo.thumb_url == f"/storage/thumbnails/{photo.filename}"
    original, thumb = local_files(photo)
    assert original.exists() and thumb.exists()
    assert original.read_bytes() == jpeg()
    assert (await admin.get(photo.storage_url)).content == jpeg()
    assert (await admin.get(photo.thumb_url)).content == thumb.read_bytes()
    assert r2.delete_object.call_count == failed_upload - 1
    response = await admin.post(f"/manage/photos/{photo.id}/delete")
    assert response.status_code == 302
    assert not original.exists() and not thumb.exists()


async def test_successful_transfer_switches_both_urls_and_cleans_files(
    admin, database, r2
):
    photo = await post_photo(admin, database)
    assert r2.put_object.call_count == 2
    assert photo.storage_url == f"https://media.example.org/originals/{photo.filename}"
    assert photo.thumb_url == f"https://media.example.org/thumbnails/{photo.filename}"
    assert not any(path.exists() for path in local_files(photo))


async def test_previous_local_links_follow_transferred_original_and_thumbnail(
    admin, database, r2
):
    photo = await post_photo(admin, database)
    await admin.post("/manage/logout")
    for folder, target in [
        ("originals", photo.storage_url),
        ("thumbnails", photo.thumb_url),
    ]:
        url = f"/storage/{folder}/{photo.filename}"
        response = await admin.get(url)
        assert response.status_code == 307
        assert response.headers["location"] == target
        assert (await admin.head(url)).status_code == 307
    assert (await admin.get("/storage/originals/missing.jpg")).status_code == 404
    async with database() as db:
        (await db.get(Photo, photo.id)).is_published = False
        await db.commit()
    assert (await admin.get(url)).status_code == 404


async def test_local_photo_links_require_publication_or_admin_login(admin, database):
    photo = await post_photo(admin, database)
    async with database() as db:
        (await db.get(Photo, photo.id)).is_published = False
        await db.commit()
    response = await admin.get(photo.storage_url, headers={"Range": "bytes=0-15"})
    assert response.status_code == 206
    assert response.headers["cache-control"] == "private, no-cache"
    assert response.content == jpeg()[:16]
    assert (await admin.head(photo.thumb_url)).status_code == 200
    await admin.post("/manage/logout")
    for url in [photo.storage_url, photo.thumb_url]:
        assert (await admin.get(url)).status_code == 404
        assert (await admin.head(url)).status_code == 404


async def test_unlisted_local_files_are_never_served(client):
    path = Path(settings.storage_path) / "originals" / "unregistered.jpg"
    path.write_bytes(jpeg())
    try:
        url = "/storage/originals/unregistered.jpg"
        assert (await client.get(url)).status_code == 404
        assert (await client.get("/storage/originals/.gitkeep")).status_code == 404
        assert (await client.post(url)).status_code == 405
    finally:
        path.unlink()


async def test_published_local_photo_is_visible_without_login(admin, database):
    photo = await post_photo(admin, database)
    await admin.post("/manage/logout")
    response = await admin.get(photo.storage_url)
    assert response.status_code == 200
    assert response.content == jpeg()
    assert (await admin.get(photo.thumb_url)).status_code == 200


@pytest.mark.parametrize(
    "url", ["https://", "https://bad host/", "https://cdn.invalid/?test"]
)
async def test_incomplete_public_url_never_disposes_local_images(
    admin, database, r2, monkeypatch, url
):
    monkeypatch.setattr(settings, "r2_public_url", url)
    photo = await post_photo(admin, database)
    r2.put_object.assert_not_called()
    assert all(path.exists() for path in local_files(photo))


async def test_migration_retries_png_with_correct_mime_and_keeps_source(
    admin, database, r2
):
    from scripts.migrate_to_r2 import migrate

    stream = BytesIO()
    Image.new("RGBA", (80, 40), "teal").save(stream, "PNG")
    r2.put_object.side_effect = OSError("offline")
    await admin.post(
        "/manage/photos/upload",
        files={"files": ("name.jpg", stream.getvalue(), "image/jpeg")},
    )
    async with database() as db:
        photo = (await db.scalars(select(Photo))).one()
    original = Path(settings.storage_path) / "originals" / photo.filename
    thumb = (
        Path(settings.storage_path) / "thumbnails" / original.with_suffix(".jpg").name
    )
    assert original.exists() and thumb.exists()
    r2.reset_mock(side_effect=True)
    assert await migrate() == 0
    assert await migrate() == 0
    assert original.exists() and thumb.exists()
    assert [call.kwargs["ContentType"] for call in r2.put_object.call_args_list] == [
        "image/png",
        "image/jpeg",
    ]
    async with database() as db:
        photo = await db.get(Photo, photo.id)
        assert (
            photo.storage_url == f"https://media.example.org/originals/{original.name}"
        )
        assert photo.thumb_url == f"https://media.example.org/thumbnails/{thumb.name}"
    assert (await admin.post(f"/manage/photos/{photo.id}/delete")).status_code == 302
    assert [call.kwargs["Key"] for call in r2.delete_object.call_args_list] == [
        f"thumbnails/{thumb.name}",
        f"originals/{original.name}",
    ]


@pytest.mark.parametrize(
    "setting,value,status",
    [("r2_secret_key", "", 503), ("r2_public_url", "https://another.example.org", 409)],
)
async def test_remote_delete_checks_config_before_deleting(
    admin, database, r2, monkeypatch, setting, value, status
):
    photo = await post_photo(admin, database)
    monkeypatch.setattr(settings, setting, value)
    response = await admin.post(f"/manage/photos/{photo.id}/delete")
    assert response.status_code == status
    assert 'role="alert"' in response.text
    r2.delete_object.assert_not_called()
    async with database() as db:
        assert await db.get(Photo, photo.id) is not None


async def test_storage_failure_preserves_record_and_skips_original(admin, database, r2):
    photo = await post_photo(admin, database)
    r2.delete_object.side_effect = OSError("internal storage error")
    response = await admin.post(f"/manage/photos/{photo.id}/delete")
    assert response.status_code == 503
    assert "internal storage error" not in response.text
    assert r2.delete_object.call_count == 1
    assert r2.delete_object.call_args.kwargs["Key"].startswith("thumbnails/")
    async with database() as db:
        assert await db.get(Photo, photo.id) is not None


async def test_stale_form_cannot_delete_another_photo_with_reused_id(admin, database):
    photo = await post_photo(admin, database)
    for url in ("/manage/photos", f"/manage/photos/{photo.id}/edit"):
        page = await admin.get(url)
        assert f'name="filename" value="{photo.filename}"' in page.text
    url = f"/manage/photos/{photo.id}/delete"
    stale = await admin.post(url, data={"filename": "old.jpg"})
    assert stale.status_code == 409
    assert all(path.exists() for path in local_files(photo))
    async with database() as db:
        assert await db.get(Photo, photo.id) is not None
    correct = await admin.post(url, data={"filename": photo.filename})
    assert correct.status_code == 302
    assert not any(path.exists() for path in local_files(photo))


async def test_missing_r2_public_url_uses_local_storage(
    admin, database, r2, monkeypatch
):
    monkeypatch.setattr(settings, "r2_public_url", "")
    photo = await post_photo(admin, database)
    r2.put_object.assert_not_called()
    assert all(path.exists() for path in local_files(photo))


async def test_db_failure_after_transfer_keeps_originals(
    admin, database, r2, monkeypatch
):
    def no_commit():
        session = database()
        session.commit = AsyncMock(side_effect=OSError("disk full"))
        return session

    monkeypatch.setattr("app.photos.transfer.AsyncSessionLocal", no_commit)
    photo = await post_photo(admin, database)
    assert r2.put_object.call_count == 2
    assert r2.delete_object.call_count == 2
    assert photo.storage_url.startswith("/storage/")
    assert photo.thumb_url.startswith("/storage/")
    assert all(path.exists() for path in local_files(photo))


async def test_committed_r2_urls_are_never_cleaned_up_when_commit_result_is_lost(
    admin, database, r2, monkeypatch
):
    def lost_commit_result():
        session = database()
        commit = session.commit

        async def commit_then_fail():
            await commit()
            raise OSError("commit result lost")

        session.commit = commit_then_fail
        return session

    monkeypatch.setattr("app.photos.transfer.AsyncSessionLocal", lost_commit_result)
    photo = await post_photo(admin, database)
    assert photo.storage_url.startswith("https://media.example.org/originals/")
    assert photo.thumb_url.startswith("https://media.example.org/thumbnails/")
    r2.delete_object.assert_not_called()
    assert not any(path.exists() for path in local_files(photo))


async def test_unconfirmed_transfer_preserves_both_copies(
    admin, database, r2, monkeypatch
):
    monkeypatch.setattr(
        "app.photos.transfer.AsyncSessionLocal",
        MagicMock(side_effect=OSError("offline")),
    )
    photo = await post_photo(admin, database)
    assert r2.put_object.call_count == 2
    r2.delete_object.assert_not_called()
    assert photo.storage_url.startswith("/storage/")
    assert all(path.exists() for path in local_files(photo))


async def test_background_task_does_not_modify_reused_id(database, tmp_path, r2):
    replacement = Photo(filename="new.jpg", storage_url="/storage/originals/new.jpg")
    async with database() as db:
        db.add(replacement)
        await db.commit()
    old = tmp_path / "old.jpg"
    old.write_bytes(jpeg())
    assert not await transfer_to_r2(replacement.id, old, old, "image/jpeg")
    async with database() as db:
        photo = await db.get(Photo, replacement.id)
        assert photo.storage_url == replacement.storage_url
    assert r2.delete_object.call_count == 2


async def test_tagging_error_does_not_block_transfer(
    admin, database, r2, monkeypatch, caplog
):
    monkeypatch.setattr(
        "app.photos.uploads.generate_tags",
        AsyncMock(side_effect=RuntimeError("offline")),
    )
    photo = await post_photo(admin, database)
    assert "AI 태깅 실패" in caplog.text
    assert photo.storage_url.startswith("https://media.example.org/")
    assert photo.ai_tags is None
    assert not any(path.exists() for path in local_files(photo))


@pytest.mark.parametrize("manual", [[], ["manual"]])
async def test_new_upload_cannot_undo_manual_tag_save_or_clear(
    admin, database, monkeypatch, manual
):
    async def delayed(_):
        async with database() as db:
            photo = (await db.scalars(select(Photo))).one()
            photo.ai_tags = manual
            await db.commit()
        return ["automatic"]

    tagger = AsyncMock(side_effect=delayed)
    monkeypatch.setattr("app.photos.uploads.generate_tags", tagger)
    photo = await post_photo(admin, database)
    tagger.assert_awaited_once()
    assert photo.ai_tags == manual


async def test_tags_can_only_be_filled_once_by_new_upload(admin, database, monkeypatch):
    from app.photos.uploads import _add_tags

    pipeline = AsyncMock()
    tagger = AsyncMock(return_value=["initial"])
    monkeypatch.setattr("app.admin.uploads.process_photo_pipeline", pipeline)
    monkeypatch.setattr("app.photos.uploads.generate_tags", tagger)
    photo = await post_photo(admin, database)
    photo_id, files = pipeline.await_args.args
    await _add_tags(photo_id, files)
    await _add_tags(photo_id, files)
    async with database() as db:
        current = await db.get(Photo, photo.id)
        assert current.ai_tags == ["initial"]
        current.ai_tags = []
        await db.commit()
    await _add_tags(photo_id, files)
    tagger.assert_awaited_once()
    async with database() as db:
        assert (await db.get(Photo, photo_id)).ai_tags == []
