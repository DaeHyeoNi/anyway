from datetime import datetime

import pytest

from app.photos.models import Photo


@pytest.fixture
def photo():
    return Photo(
        filename="sample.jpg",
        storage_url="/storage/originals/sample.jpg",
        thumb_url="/storage/thumbnails/sample.jpg",
        title="Test photo",
        is_published=True,
        taken_at=datetime(2024, 3, 9, 11, 58, 23),
    )


async def test_modal_date_is_portable(client, database, photo):
    async with database() as db:
        db.add(photo)
        await db.commit()

    response = await client.get(f"/photos/{photo.id}/data")
    assert response.status_code == 200
    assert response.json()["taken_at"] == "2024. 3. 9."


async def test_unpublished_photo_only_visible_in_admin(admin, database, photo):
    photo.is_published = False
    async with database() as db:
        db.add(photo)
        await db.commit()

    assert (await admin.get(f"/photos/{photo.id}")).status_code == 404
    assert (await admin.get(f"/photos/{photo.id}/data")).status_code == 404
    assert photo.title not in (await admin.get("/photos/")).text
    assert photo.title in (await admin.get(f"/manage/photos/{photo.id}/edit")).text
