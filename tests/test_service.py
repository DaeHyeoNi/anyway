"""사진 보관 및 조회 테스트."""

from io import BytesIO
from unittest.mock import AsyncMock, MagicMock

from PIL import Image

from app.config import settings
from app.photos.images import prepare_image, thumbnail_name


def test_prepare_original_and_thumbnail_in_new_storage(tmp_path, monkeypatch):
    storage = tmp_path / "new_storage"
    monkeypatch.setattr(settings, "storage_path", str(storage))
    stream = BytesIO()
    Image.new("RGB", (2000, 1000), "teal").save(stream, format="JPEG")

    prepared = prepare_image(stream, "sample")

    assert prepared.original.parent == storage / "originals"
    assert prepared.original.read_bytes() == stream.getvalue()
    assert prepared.thumbnail.parent == storage / "thumbnails"
    assert prepared.width == 2000
    assert prepared.height == 1000
    with Image.open(prepared.thumbnail) as thumbnail:
        assert thumbnail.size == (800, 400)


def test_legacy_thumbnails_keep_original_suffix():
    assert thumbnail_name("old.png", "/storage/thumbnails/old.png") == "old.png"
    assert thumbnail_name("new.png", "/storage/thumbnails/new.jpg") == "new.jpg"


async def test_get_published_photos_wildcard_escaped():
    """country 파라미터의 % 문자가 이스케이프되어 SQL에 전달됨"""
    mock_db = MagicMock()
    mock_result = MagicMock()
    mock_result.scalars.return_value.all.return_value = []
    mock_db.execute = AsyncMock(return_value=mock_result)

    from app.photos.service import get_published_photos

    # % 와일드카드 포함 country — 예외 없이 실행되어야 함
    result = await get_published_photos(mock_db, country="%")

    assert result == []
    mock_db.execute.assert_called_once()

    # 실제 SQL 문자열에서 이스케이프 확인
    stmt = mock_db.execute.call_args[0][0]
    compiled = stmt.compile(compile_kwargs={"literal_binds": True})
    assert r"\%" in str(compiled)
