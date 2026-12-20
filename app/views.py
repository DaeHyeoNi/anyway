"""라우터가 공유하는 템플릿과 정적 리소스 경로."""

from pathlib import Path

from fastapi.templating import Jinja2Templates

_APP_DIR = Path(__file__).resolve().parent
STATIC_DIR = _APP_DIR.parent / "static"
templates = Jinja2Templates(directory=_APP_DIR / "templates")
