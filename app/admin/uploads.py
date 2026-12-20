"""관리자 사진 선택·업로드 요청 처리."""

import asyncio
import logging
from uuid import UUID

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    Form,
    HTTPException,
    Request,
    UploadFile,
)
from fastapi.responses import JSONResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from app.auth.deps import RequireAdmin
from app.config import settings
from app.database import get_db
from app.photos.geocoding import reverse_geocode
from app.photos.images import preview_metadata
from app.photos.uploads import create_photo_from_upload, process_photo_pipeline
from app.photos.validation import InvalidPhoto

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/photos", dependencies=[Depends(RequireAdmin())])
templates = Jinja2Templates(directory="app/templates")


def _page(request: Request, count: int = 0, errors: list[str] | None = None):
    return templates.TemplateResponse(
        request,
        "admin/upload.html",
        {
            "success": f"{count}장 업로드 완료" if count else None,
            "error": "\n".join(errors or []),
            "max_upload_bytes": settings.max_upload_bytes,
        },
    )


@router.get("/upload")
async def upload_page(request: Request):
    return _page(request)


@router.post("/exif")
async def read_exif(file: UploadFile):
    try:
        exif = await run_in_threadpool(preview_metadata, file.file)
    except InvalidPhoto as exc:
        raise HTTPException(exc.status_code, detail=str(exc)) from exc

    has_gps = "latitude" in exif and "longitude" in exif
    location = None
    if has_gps:
        try:
            async with asyncio.timeout(3):
                location = await reverse_geocode(exif["latitude"], exif["longitude"])
        except TimeoutError:
            # 지명 확인은 저장 후에도 할 수 있다. GPS 유무는 먼저 반환한다.
            pass
    return {
        "camera": exif.get("camera", ""),
        "taken_at": exif["taken_at"].date().isoformat() if exif.get("taken_at") else "",
        "location": location or "",
        "has_metadata": bool(exif),
        "has_gps": has_gps,
    }


@router.post("/upload")
async def upload_photo(
    request: Request,
    background_tasks: BackgroundTasks,
    files: list[UploadFile],
    upload_id: UUID | None = Form(None),
    title: str = Form(""),
    location: str = Form(""),
    latitude: str = Form(""),
    longitude: str = Form(""),
    camera: str = Form(""),
    taken_at: str = Form(""),
    description: str = Form(""),
    db: AsyncSession = Depends(get_db),
):
    fields = {
        "title": title.strip(),
        "location": location.strip(),
        "latitude": latitude.strip(),
        "longitude": longitude.strip(),
        "camera": camera.strip(),
        "taken_at": taken_at.strip(),
        "description": description.strip(),
    }

    results = []
    for file in files:
        name = file.filename or "사진"
        try:
            photo, image = await create_photo_from_upload(
                file.file, db, fields, upload_id
            )
        except InvalidPhoto as exc:
            results.append({"name": name, "error": str(exc), "status": exc.status_code})
        except Exception:
            logger.exception("사진 저장 실패")
            results.append(
                {"name": name, "error": "사진을 저장하지 못했습니다.", "status": 500}
            )
        else:
            if image is not None:
                background_tasks.add_task(process_photo_pipeline, photo.id, image)
            results.append(
                {
                    "name": name,
                    "id": photo.id,
                    "status": 201 if image else 200,
                    "has_gps": photo.latitude is not None
                    and photo.longitude is not None,
                }
            )

    errors = [f"{item['name']}: {item['error']}" for item in results if "error" in item]
    count = len(results) - len(errors)
    if "application/json" in request.headers.get("accept", ""):
        status = results[0]["status"] if len(results) == 1 else 200
        return JSONResponse({"uploaded": count, "results": results}, status_code=status)
    return _page(request, count, errors)
