"""사진의 공개 여부와 현재 저장 위치를 확인한 뒤 로컬 주소에 응답한다."""

from pathlib import Path

from fastapi import HTTPException, Request
from fastapi.responses import RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select
from starlette.types import Scope

from app.auth.deps import has_admin_session
from app.database import AsyncSessionLocal
from app.photos.models import Photo
from app.storage import public_base_url


class PhotoFiles(StaticFiles):
    def __init__(self, directory: Path):
        super().__init__(directory=directory)
        self.folder = directory.name
        self.column = {
            "originals": Photo.storage_url,
            "thumbnails": Photo.thumb_url,
        }[self.folder]

    async def get_response(self, path: str, scope: Scope) -> Response:
        if scope["method"] not in ("GET", "HEAD"):
            raise HTTPException(405, headers={"Allow": "GET, HEAD"})
        if not path or Path(path).name != path or path.startswith("."):
            raise HTTPException(404)

        request = Request(scope)
        key = f"{self.folder}/{path}"
        local = f"/storage/{key}"
        public = public_base_url()
        remote = f"{public}/{key}" if public else None
        urls = [local, remote] if remote else [local]
        stmt = select(self.column).where(self.column.in_(urls))
        if not has_admin_session(request):
            stmt = stmt.where(Photo.is_published.is_(True))
        async with AsyncSessionLocal() as db:
            current = await db.scalar(stmt)
        if not current:
            raise HTTPException(404)

        # 페이지를 연 뒤 백그라운드 이전이 끝나 로컬 사본이 없어졌을 수 있다.
        if current == remote:
            if current == str(request.url).split("?", 1)[0]:
                raise HTTPException(404)
            return RedirectResponse(
                current, headers={"Cache-Control": "private, no-store"}
            )

        response = await super().get_response(path, scope)
        # 비공개 전환 후에는 캐시를 재사용하기 전에 권한을 다시 확인한다.
        response.headers["Cache-Control"] = "private, no-cache"
        return response
