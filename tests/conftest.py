import os
from tempfile import TemporaryDirectory

import pytest_asyncio
from httpx import ASGITransport, AsyncClient

# 앱 모듈을 불러오기 전에 로컬 DB, 사진, 외부 서비스와 분리한다.
_storage = TemporaryDirectory(prefix="anyway-tests-")
os.environ.update(
    DATABASE_URL="sqlite+aiosqlite://",
    STORAGE_PATH=_storage.name,
    SECRET_KEY="test-secret-key-for-testing-only",
    ADMIN_ID="testadmin",
    ADMIN_PASSWORD="testpass",
    GEMINI_API_KEY="",
    R2_ENDPOINT="",
    R2_ACCESS_KEY="",
    R2_SECRET_KEY="",
)


def pytest_unconfigure(config):
    _storage.cleanup()


@pytest_asyncio.fixture
async def database():
    """각 테스트에 독립적인 SQLite 메모리 DB와 세션 팩터리를 제공한다."""
    from app.database import AsyncSessionLocal, engine
    from app.photos.models import Base

    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        yield AsyncSessionLocal
    finally:
        await engine.dispose()


@pytest_asyncio.fixture
async def client(database):
    from app.main import app

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


@pytest_asyncio.fixture
async def admin(client):
    response = await client.post(
        "/manage/login", data={"admin_id": "testadmin", "password": "testpass"}
    )
    assert response.status_code == 302
    return client
