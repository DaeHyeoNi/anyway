import json
from unittest.mock import AsyncMock

import httpx
import pytest

from app.config import settings
from app.photos.models import Photo


@pytest.fixture
async def saved(database, monkeypatch):
    base = "https://media.example.org"
    monkeypatch.setattr(settings, "r2_public_url", base)
    monkeypatch.setattr(settings, "gemini_api_key", "test-only")
    photo = Photo(
        filename="remote.png",
        storage_url=f"{base}/originals/remote.png",
        thumb_url=f"{base}/thumbnails/remote.jpg",
        ai_tags=["original"],
    )
    async with database() as db:
        db.add(photo)
        await db.commit()
    return photo


async def test_no_key_makes_no_download_and_retains_old_tags(admin, saved, monkeypatch):
    monkeypatch.setattr(settings, "gemini_api_key", "")
    download = AsyncMock()
    monkeypatch.setattr("app.photos.tagging.httpx.AsyncClient", download)
    response = await admin.post(f"/manage/photos/{saved.id}/regenerate-tags")
    assert 'value="original"' in response.text
    download.assert_not_called()


async def test_regenerate_downloads_thumbnail_and_closes_stream(
    admin, database, saved, monkeypatch
):
    received = []
    requests = []

    async def respond(request):
        requests.append(str(request.url))
        return httpx.Response(200, content=b"thumbnail")

    async def tag(stream):
        received.append(stream)
        assert stream.read() == b"thumbnail"
        return ["landscape"]

    original_client = httpx.AsyncClient
    monkeypatch.setattr(
        "app.photos.tagging.httpx.AsyncClient",
        lambda **kw: original_client(transport=httpx.MockTransport(respond)),
    )
    monkeypatch.setattr("app.photos.tagging.generate_tags", tag)
    response = await admin.post(f"/manage/photos/{saved.id}/regenerate-tags")
    assert requests == [saved.thumb_url]
    assert len(received) == 1 and received[0].closed
    assert "landscape" in response.text
    async with database() as db:
        assert (await db.get(Photo, saved.id)).ai_tags == ["landscape"]


async def test_regeneration_failure_retains_existing_tags_and_hides_details(
    admin, database, saved, monkeypatch
):
    monkeypatch.setattr(
        "app.admin.router.tags_for_photo",
        AsyncMock(side_effect=OSError("internal details")),
    )
    response = await admin.post(f"/manage/photos/{saved.id}/regenerate-tags")
    assert "internal details" not in response.text
    assert 'value="original"' in response.text
    async with database() as db:
        assert (await db.get(Photo, saved.id)).ai_tags == ["original"]


@pytest.mark.parametrize("fields", [{}, {"ai_tags": ""}, {"ai_tags": "stale, tags"}])
async def test_metadata_save_never_replaces_existing_tags(
    admin, database, saved, monkeypatch, fields
):
    regenerate = AsyncMock()
    monkeypatch.setattr("app.admin.router.tags_for_photo", regenerate)
    response = await admin.post(
        f"/manage/photos/{saved.id}/edit",
        data={"title": "New title", "filename": saved.filename, **fields},
    )
    assert response.status_code == 200
    regenerate.assert_not_awaited()
    async with database() as db:
        current = await db.get(Photo, saved.id)
        assert current.title == "New title"
        assert current.ai_tags == ["original"]


async def test_manual_tags_are_separate_and_stale_tabs_cannot_replace_them(
    admin, database, saved, monkeypatch
):
    regenerate = AsyncMock(return_value=["generated"])
    monkeypatch.setattr("app.admin.router.tags_for_photo", regenerate)
    url = f"/manage/photos/{saved.id}"
    headers = {"Accept": "application/json"}
    fields = {
        "filename": saved.filename,
        "previous_tags": json.dumps(saved.ai_tags),
        "ai_tags": "노을, sea, 노을, ,",
        "title": "Do not save this title",
    }
    edited = await admin.post(f"{url}/tags", data=fields, headers=headers)
    assert edited.status_code == 200
    assert edited.json()["ai_tags"] == ["노을", "sea"]
    for action in ("tags", "regenerate-tags"):
        conflict = await admin.post(f"{url}/{action}", data=fields, headers=headers)
        assert conflict.status_code == 409
        assert "변경" in conflict.json()["error"]
    regenerate.assert_not_awaited()
    async with database() as db:
        current = await db.get(Photo, saved.id)
        assert current.title is None
        assert current.ai_tags == ["노을", "sea"]
    cleared = await admin.post(
        f"{url}/tags",
        headers=headers,
        data={**fields, "previous_tags": '["노을","sea"]', "ai_tags": ""},
    )
    assert cleared.json()["ai_tags"] == []
    async with database() as db:
        assert (await db.get(Photo, saved.id)).ai_tags == []


async def test_slow_regeneration_does_not_replace_newer_manual_tags(
    admin, database, saved, monkeypatch
):
    async def generate_while_editing(photo):
        async with database() as db:
            current = await db.get(Photo, photo.id)
            current.ai_tags = ["hand-picked"]
            await db.commit()
        return ["delayed"]

    monkeypatch.setattr("app.admin.router.tags_for_photo", generate_while_editing)
    response = await admin.post(
        f"/manage/photos/{saved.id}/regenerate-tags",
        data={"filename": saved.filename, "previous_tags": '["original"]'},
        headers={"Accept": "application/json"},
    )
    assert response.status_code == 409
    async with database() as db:
        assert (await db.get(Photo, saved.id)).ai_tags == ["hand-picked"]
