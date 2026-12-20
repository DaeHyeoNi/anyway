"""사진 번호가 재사용되어도 이전 탭과 처리 중인 작업은 새 사진을 바꾸지 않는다."""

from unittest.mock import AsyncMock

import pytest

from app.photos.models import Photo


async def add_photo(database, name):
    async with database() as db:
        photo = Photo(
            filename=name,
            storage_url=f"/storage/originals/{name}",
            title=name,
            ai_tags=["original"],
            is_published=False,
        )
        db.add(photo)
        await db.commit()
        return photo


async def replace_photo(database, old):
    async with database() as db:
        await db.delete(await db.get(Photo, old.id))
        await db.commit()
    replacement = await add_photo(database, "new.jpg")
    assert replacement.id == old.id


async def assert_new_photo_unchanged(database, photo_id):
    async with database() as db:
        current = await db.get(Photo, photo_id)
        assert current.filename == current.title == "new.jpg"
        assert current.ai_tags == ["original"]
        assert not current.is_published


@pytest.mark.parametrize("action", ["edit", "tags", "regenerate-tags", "delete"])
async def test_old_form_cannot_change_reused_id(admin, database, monkeypatch, action):
    old = await add_photo(database, "old.jpg")
    view = await admin.get(f"/manage/photos/{old.id}/edit")
    await replace_photo(database, old)
    tagger = AsyncMock(return_value=["changed"])
    monkeypatch.setattr("app.admin.router.tags_for_photo", tagger)

    response = await admin.post(
        f"/manage/photos/{old.id}/{action}",
        data={
            "filename": old.filename,
            "previous_tags": '["original"]',
            "title": "Changed",
            "is_published": "on",
        },
    )

    assert response.status_code == 409
    assert 'role="alert"' in response.text
    tagger.assert_not_awaited()
    await assert_new_photo_unchanged(database, old.id)
    assert view.text.count(f'name="filename" value="{old.filename}"') == 3


@pytest.mark.parametrize("action", ["edit", "regenerate-tags"])
async def test_id_reused_during_remote_request(admin, database, monkeypatch, action):
    old = await add_photo(database, "old.jpg")

    async def replace_during_request(*args):
        await replace_photo(database, old)
        return ["changed"] if action == "regenerate-tags" else (0.0, 20.0)

    monkeypatch.setattr("app.admin.router.tags_for_photo", replace_during_request)
    monkeypatch.setattr("app.photos.service.forward_geocode", replace_during_request)
    response = await admin.post(
        f"/manage/photos/{old.id}/{action}",
        data={"filename": old.filename, "location": "City", "is_published": "on"},
    )
    await assert_new_photo_unchanged(database, old.id)
    assert response.status_code == 409
