"""실제 multipart와 브라우저 상태 전환 검사. 실행 명령은 README 참조."""

import asyncio
import socket
import zipfile
from io import BytesIO
from unittest.mock import AsyncMock

import piexif
import pytest
import uvicorn
from PIL import Image
from playwright.async_api import async_playwright, expect
from sqlalchemy import select

from app.main import app
from app.photos.models import Photo


def jpeg(name="phone.jpg", model="Test Phone", *, noisy=False, gps=False):
    image = (
        Image.effect_noise((1200, 1600), 100)
        if noisy
        else Image.new("RGB", (80, 60), "teal")
    )
    data = BytesIO()
    tags = {
        "0th": {piexif.ImageIFD.Model: model.encode()},
        "Exif": {piexif.ExifIFD.DateTimeOriginal: b"2026:01:02 13:14:15"},
    }
    if gps:
        tags["GPS"] = {
            piexif.GPSIFD.GPSLatitudeRef: b"N",
            piexif.GPSIFD.GPSLatitude: ((0, 1), (0, 1), (0, 1)),
            piexif.GPSIFD.GPSLongitudeRef: b"E",
            piexif.GPSIFD.GPSLongitude: ((20, 1), (0, 1), (0, 1)),
        }
    image.save(data, "JPEG", exif=piexif.dump(tags))
    return {"name": name, "mimeType": "image/jpeg", "buffer": data.getvalue()}


@pytest.fixture
async def site(database):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        server = uvicorn.Server(uvicorn.Config(app, log_level="error", ws="none"))
        task = asyncio.create_task(server.serve(sockets=[sock]))
        try:
            async with asyncio.timeout(10):
                while not server.started:
                    if task.done():
                        await task
                    await asyncio.sleep(0.02)
            yield f"http://127.0.0.1:{sock.getsockname()[1]}"
        finally:
            server.should_exit = True
            await task


@pytest.fixture(params=["chromium", "webkit"])
async def page(site, request):
    async with async_playwright() as pw:
        browser = await pw[request.param].launch(headless=True)
        context = await browser.new_context(
            base_url=site,
            viewport={"width": 375, "height": 812},
            has_touch=True,
            is_mobile=True,
        )
        page = await context.new_page()
        page.set_default_timeout(5000)
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))

        async def local_only(route):
            if route.request.url.startswith((site + "/", "blob:" + site + "/")):
                await route.continue_()
            else:
                await route.abort()

        await page.route("**/*", local_only)
        response = await context.request.post(
            "/manage/login", form={"admin_id": "testadmin", "password": "testpass"}
        )
        assert response.ok
        await page.goto("/manage/photos/upload")
        await expect(page.locator("#file-picker")).to_be_visible()
        try:
            yield page
            assert not errors
        finally:
            await browser.close()


async def test_preview_preserves_manual_edits_and_ignores_late_responses(page):
    waiting = asyncio.Event()
    release = asyncio.Event()

    async def slow_preview(route):
        waiting.set()
        await release.wait()
        await route.fulfill(
            json={"camera": "Old", "has_metadata": True, "taken_at": "2000-01-01"}
        )

    await page.route("**/photos/exif", slow_preview, times=1)
    await page.locator("#photos").set_input_files(jpeg("first.jpg"))
    await asyncio.wait_for(waiting.wait(), 5)
    await page.locator("#originals").set_input_files(jpeg("second.jpg", "New"))
    camera = page.locator("[name=camera]")
    await expect(camera).to_have_value("New")
    release.set()
    await expect(page.locator("[name=taken_at]")).to_have_value("2026-01-02")

    waiting.clear()
    release.clear()
    await page.route("**/photos/exif", slow_preview, times=1)
    await page.locator("#photos").set_input_files(jpeg("first.jpg"))
    await asyncio.wait_for(waiting.wait(), 5)
    await camera.fill("Manual")
    release.set()
    await expect(page.locator("#metadata-status")).to_contain_text("GPS")
    await expect(camera).to_have_value("Manual")
    await page.locator("#photos").set_input_files([jpeg(), jpeg()])
    await expect(camera).to_have_value("")
    await expect(page.locator("[name=taken_at]")).to_have_value("")


async def test_mixed_batch_retries_only_failed_files(page, database):
    uploads = 0

    async def fail_once(route):
        nonlocal uploads
        uploads += 1
        if uploads == 2:
            await route.fulfill(status=413, body="Request Entity Too Large")
        else:
            await route.continue_()

    await page.route("**/photos/upload", fail_once)
    files = [jpeg("같은 이름.jpg", "One"), jpeg("같은 이름.jpg", "Two")]
    await page.locator("#photos").set_input_files(files)
    await page.locator("[name=title]").fill("One title")
    await page.locator("[type=submit]").click()
    await expect(page.locator("#upload-status")).to_contain_text("2장 중 1장")
    await expect(page.locator("#queue")).to_contain_text("용량")
    await page.get_by_role("button", name="1장 다시 시도").click()
    await expect(page.locator("#upload-status")).to_contain_text("2장 중 2장")
    await expect(page.locator("[type=submit]")).to_be_disabled()
    assert uploads == 3
    async with database() as db:
        photos = list(await db.scalars(select(Photo).order_by(Photo.id)))
        assert [photo.camera for photo in photos] == ["One", "Two"]
        assert [photo.title for photo in photos] == ["One title"] * 2


async def test_mobile_preview_does_not_reencode_original(page, database, monkeypatch):
    from app.admin import uploads

    sizes = []
    preview_metadata = uploads.preview_metadata

    def measure(stream):
        sizes.append(stream.seek(0, 2))
        return preview_metadata(stream)

    monkeypatch.setattr(uploads, "preview_metadata", measure)
    photo = jpeg(noisy=True)
    assert len(photo["buffer"]) > 1024 * 1024
    await page.locator("#originals").set_input_files(photo)
    await expect(page.locator("[name=camera]")).to_have_value("Test Phone")
    assert sizes == [256 * 1024]
    await page.locator("[type=submit]").click()
    await expect(page.locator("#upload-status")).to_contain_text("1장 중 1장")
    async with database() as db:
        saved = (await db.scalars(select(Photo))).one()
        response = await page.request.get(saved.storage_url)
        assert await response.body() == photo["buffer"]
        assert saved.taken_at.hour == 13


async def test_session_expiry_does_not_discard_selection(page):
    await page.locator("#photos").set_input_files([jpeg("01.jpg"), jpeg("02.jpg")])
    await page.context.clear_cookies()
    await page.locator("[type=submit]").click()
    await expect(page.locator("#login-again")).to_be_visible()
    await expect(page.locator("#queue li")).to_have_count(2)
    await expect(page.locator("[type=submit]")).to_be_enabled()
    assert page.url.endswith("/manage/photos/upload")


async def test_cancel_empty_selection_and_select_same_file_again(page):
    await page.locator("#photos").set_input_files(jpeg())
    await expect(page.locator("#queue li")).to_have_count(1)
    await page.locator("#photos").set_input_files([])
    await expect(page.locator("#queue li")).to_have_count(1)
    await page.locator("[data-remove]").click()
    await expect(page.locator("#queue li")).to_have_count(0)
    await expect(page.locator("[type=submit]")).to_be_disabled()
    await page.locator("#photos").set_input_files(jpeg())
    await expect(page.locator("[name=camera]")).to_have_value("Test Phone")
    await expect(page.locator("[type=submit]")).to_be_enabled()


async def test_document_picker_and_cancel_retaining_selection(page):
    await page.add_init_script("""
        window.showOpenFilePicker = async options => {
            window.pickerOptions = options;
            if (window.cancelSelection) throw new DOMException('cancel', 'AbortError');
            return [{getFile: () => new File(['data'], 'local.heic', {type: 'image/heic'})}];
        };
    """)
    await page.route(
        "**/photos/exif",
        lambda route: route.fulfill(
            json={
                "camera": "Device",
                "has_metadata": True,
                "has_gps": True,
                "location": "",
            }
        ),
    )
    await page.reload()
    await page.locator("#file-picker").click()
    await expect(page.locator("#queue")).to_contain_text("local.heic")
    await expect(page.locator("#metadata-status")).to_contain_text("GPS가 있습니다")
    assert "types" not in await page.evaluate("window.pickerOptions")
    await page.evaluate("window.cancelSelection = true")
    await page.locator("#file-picker").click()
    await expect(page.locator("#queue")).to_contain_text("local.heic")


async def test_document_picker_falls_back_to_unfiltered_input(page):
    await page.add_init_script("window.showOpenFilePicker = undefined")
    await page.reload()
    async with page.expect_file_chooser() as chooser:
        await page.locator("#file-picker").click()
    picker = await chooser.value
    assert await picker.element.get_attribute("accept") is None
    await picker.set_files(jpeg("fallback.jpg"))
    await expect(page.locator("#queue")).to_contain_text("fallback.jpg")
    await expect(page.locator("#metadata-status")).to_contain_text("GPS가 없습니다")


async def test_retry_after_server_saved_but_response_lost(page, database):
    # WebKit에서 route.fetch()로 파일 요청을 재구성하면 multipart 본문이 달라진다.
    # 브라우저가 원래 요청을 그대로 전송한 뒤 응답만 한 번 버린다.
    await page.evaluate("""() => {
        const send = window.fetch;
        window.fetch = async function(url, options) {
            const response = await send.call(window, url, options);
            if (url.endsWith('/photos/upload') && response.status === 201) {
                window.fetch = send;
                throw new TypeError('connection lost');
            }
            return response;
        };
    }""")
    await page.locator("#photos").set_input_files(jpeg())
    await page.locator("[type=submit]").click()
    await expect(page.locator("#queue")).to_contain_text("응답을 받지 못했습니다")
    await page.get_by_role("button", name="1장 다시 시도").click()
    await expect(page.locator("#upload-status")).to_contain_text("1장 중 1장")
    async with database() as db:
        assert len(list(await db.scalars(select(Photo)))) == 1


async def test_zip_from_file_input_preserves_original(page, database, monkeypatch):
    monkeypatch.setattr(
        "app.admin.uploads.reverse_geocode", AsyncMock(return_value="Island")
    )
    monkeypatch.setattr(
        "app.photos.uploads.reverse_geocode", AsyncMock(return_value="Island")
    )
    await page.locator("#photos").set_input_files(jpeg())
    await expect(page.locator("#metadata-status")).to_contain_text("GPS가 없습니다")
    image = jpeg(gps=True)
    archive = BytesIO()
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as package:
        package.writestr("휴대폰/사진.jpg", image["buffer"])
    await page.locator("#originals").set_input_files(
        {
            "name": "원본.zip",
            "mimeType": "application/zip",
            "buffer": archive.getvalue(),
        }
    )
    await expect(page.locator("#metadata-status")).to_contain_text("GPS가 있습니다")
    await expect(page.locator("[name=location]")).to_have_value("Island")
    await page.locator("[type=submit]").click()
    await expect(page.locator("#queue")).to_contain_text("좌표 있음")
    async with database() as db:
        saved = (await db.scalars(select(Photo))).one()
        assert (saved.latitude, saved.longitude) == (0, 20)
    response = await page.request.get(saved.storage_url)
    assert await response.body() == image["buffer"]


async def test_manual_coordinates_clear_only_automatic_location(
    page, database, monkeypatch
):
    monkeypatch.setattr(
        "app.admin.uploads.reverse_geocode", AsyncMock(return_value="Old place")
    )
    monkeypatch.setattr(
        "app.photos.uploads.reverse_geocode", AsyncMock(return_value="New place")
    )
    image = jpeg(gps=True)
    image["mimeType"] = ""
    await page.locator("#originals").set_input_files(image)
    location = page.locator("[name=location]")
    await expect(location).to_have_value("Old place")
    await expect(page.locator("[data-preview]")).to_be_visible()
    await page.locator("#coordinates summary").click()
    await page.locator("[name=latitude]").fill("10")
    await expect(location).to_have_value("")
    await location.fill("Manual")
    await page.locator("[name=longitude]").fill("0")
    await expect(location).to_have_value("Manual")
    await page.locator("[type=submit]").click()
    await expect(page.locator("#queue")).to_contain_text("좌표 있음")
    async with database() as db:
        saved = (await db.scalars(select(Photo))).one()
        assert saved.location == "Manual"
        assert (saved.latitude, saved.longitude) == (10, 0)


async def test_empty_file_never_sent_and_double_submit_ignored(page, database):
    await page.locator("#photos").set_input_files(
        [
            {"name": "empty.jpg", "mimeType": "image/jpeg", "buffer": b""},
            jpeg("one.jpg"),
        ]
    )
    await expect(page.locator("#queue")).to_contain_text("빈 파일")
    await page.locator("#photo-upload").evaluate(
        "(form) => {form.requestSubmit(); form.requestSubmit()}"
    )
    await expect(page.locator("#upload-status")).to_contain_text("2장 중 1장")
    async with database() as db:
        assert len(list(await db.scalars(select(Photo)))) == 1


async def test_existing_tags_only_change_on_explicit_action(
    page, database, monkeypatch
):
    regenerate = AsyncMock(return_value=["new", "tags"])
    monkeypatch.setattr("app.admin.router.tags_for_photo", regenerate)
    async with database() as db:
        photo = Photo(
            filename="existing.jpg",
            storage_url="/storage/originals/existing.jpg",
            title="Stored",
            ai_tags=["원본", "sea & sky"],
            is_published=True,
        )
        db.add(photo)
        await db.commit()

    await page.goto(f"/manage/photos/{photo.id}/edit")
    tags = page.locator("#ai-tags")
    title = page.locator("#photo-edit [name=title]")
    await expect(tags).to_have_value("원본, sea & sky")
    await title.fill("Edited title")
    await page.locator("#photo-edit [type=submit]").click()
    await expect(page.get_by_text("저장됐습니다.", exact=True)).to_be_visible()
    await expect(tags).to_have_value("원본, sea & sky")
    regenerate.assert_not_awaited()

    await title.fill("Not submitted yet")
    await tags.fill("직접 입력, 밤")
    await page.get_by_role("button", name="태그 저장", exact=True).click()
    await expect(page.locator("#tag-status")).to_contain_text("저장했습니다")
    await expect(title).to_have_value("Not submitted yet")
    async with database() as db:
        edited = await db.get(Photo, photo.id)
        assert edited.title == "Edited title"
        assert edited.ai_tags == ["직접 입력", "밤"]
    page.once("dialog", lambda dialog: dialog.dismiss())
    await page.locator("#regenerate-tags").click()
    await expect(tags).to_have_value("직접 입력, 밤")
    regenerate.assert_not_awaited()
    page.once("dialog", lambda dialog: dialog.accept())
    await page.locator("#regenerate-tags").click()
    await expect(tags).to_have_value("new, tags")
    await expect(title).to_have_value("Not submitted yet")
    regenerate.assert_awaited_once()
    async with database() as db:
        assert (await db.get(Photo, photo.id)).ai_tags == ["new", "tags"]
