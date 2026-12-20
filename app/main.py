import logging
import mimetypes
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.sessions import SessionMiddleware

from app.admin.router import router as admin_router
from app.config import settings
from app.photos.images import FORMATS
from app.photos.router import router as photos_router
from app.tools.router import router as tools_router

logging.basicConfig(level=logging.INFO)
# HTTP 요청 URL에는 사진 좌표와 검색한 지명이 포함될 수 있다.
logging.getLogger("httpx").setLevel(logging.WARNING)

app = FastAPI(title=settings.app_name, debug=settings.debug)

app.add_middleware(SessionMiddleware, secret_key=settings.secret_key)

app.mount("/static", StaticFiles(directory="static"), name="static")
for extension, media_type in FORMATS.values():
    mimetypes.add_type(media_type, extension)
for folder in ("originals", "thumbnails"):
    directory = Path(settings.storage_path) / folder
    directory.mkdir(parents=True, exist_ok=True)
    app.mount(f"/storage/{folder}", StaticFiles(directory=directory), name=folder)

templates = Jinja2Templates(directory="app/templates")


@app.get("/")
async def index(request: Request):
    return templates.TemplateResponse(request, "index.html")


app.include_router(photos_router)
app.include_router(admin_router)
app.include_router(tools_router)


# 기존 GitHub Pages URL 호환성 유지
@app.get("/calc/")
async def calc_legacy_redirect():
    return RedirectResponse("/tools/calc", status_code=301)
