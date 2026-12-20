from datetime import datetime
from html import escape
from urllib.parse import urlencode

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


async def test_map_and_grid_render_text_and_have_direct_links(client, database, photo):
    photo.title = 'Night "lights"\n& <rain>'
    photo.location = "A & B <park>"
    photo.latitude, photo.longitude = 0, 20
    photo.thumb_url = None
    async with database() as db:
        db.add(photo)
        await db.commit()

    for url in ("/photos/", "/photos/map"):
        page = (await client.get(url)).text
        assert f'href="/photos/{photo.id}"' in page
        assert f'src="{photo.storage_url}"' in page
        assert escape(photo.location) in page
        assert "<rain>" not in page
    assert 'data-lat="0.0"' in page
    assert 'data-lng="20.0"' in page
    assert "Night" not in page.split("<script>")[-1]


async def test_unpublished_photo_only_visible_in_admin(admin, database, photo):
    photo.is_published = False
    async with database() as db:
        db.add(photo)
        await db.commit()

    assert (await admin.get(f"/photos/{photo.id}")).status_code == 404
    assert (await admin.get(f"/photos/{photo.id}/data")).status_code == 404
    assert photo.title not in (await admin.get("/photos/")).text
    assert photo.title in (await admin.get(f"/manage/photos/{photo.id}/edit")).text


async def test_tag_and_country_are_exact_and_keep_filter_state(client, database, photo):
    tag = "밤 & 낮 #1 + 50%"
    photo.ai_tags = [tag]
    photo.location = "Somewhere,  Guinea "
    async with database() as db:
        db.add(photo)
        for name, country, value, published in [
            ("other-country", "Papua New Guinea", tag, True),
            ("other-tag", "Guinea", tag + " extra", True),
            ("no-tag", "Guinea", None, True),
            ("private-photo", "Guinea", tag, False),
        ]:
            db.add(
                Photo(
                    filename=f"{name}.jpg",
                    storage_url=f"/{name}.jpg",
                    title=name,
                    location=f"City,{country}",
                    ai_tags=[value] if value else None,
                    is_published=published,
                )
            )
        await db.commit()

    detail = await client.get(f"/photos/{photo.id}")
    query = urlencode({"tag": tag})
    assert f'href="/photos/?{query}"' in detail.text
    tagged = await client.get(f"/photos/?{query}")
    assert photo.title in tagged.text and "other-country" in tagged.text
    assert "other-tag" not in tagged.text and "private-photo" not in tagged.text
    assert f'href="/photos/?country=Guinea&amp;{query}"' in tagged.text

    url = f"/photos/?country=Guinea&{query}"
    partial = await client.get(url, headers={"HX-Request": "true"})
    assert "<!DOCTYPE" not in partial.text
    assert 'id="grid"' in partial.text
    assert 'aria-current="page"' in partial.text
    assert 'href="/photos/?country=Guinea"' in partial.text
    assert photo.title in partial.text
    assert "other-country" not in partial.text and "no-tag" not in partial.text
    assert "HX-Request" in partial.headers["Vary"]
    restored = await client.get(
        url, headers={"HX-Request": "true", "HX-History-Restore-Request": "true"}
    )
    assert "<!DOCTYPE html>" in restored.text
    assert photo.title in restored.text


async def test_country_wildcards_are_literal(client, database, photo):
    photo.location = "City, A_B%"
    async with database() as db:
        db.add(photo)
        await db.commit()
    assert (
        photo.title in (await client.get("/photos/", params={"country": "A_B%"})).text
    )
    assert (
        photo.title not in (await client.get("/photos/", params={"country": "%"})).text
    )
