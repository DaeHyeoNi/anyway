import hmac
import logging

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.ext.asyncio import AsyncSession

from app.admin.uploads import router as upload_router
from app.auth.deps import RequireAdmin
from app.config import settings
from app.database import get_db
from app.photos.service import delete_photo, get_all_photos_admin, get_photo, update_photo
from app.photos.validation import InvalidPhoto

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/manage", tags=["admin"])
router.include_router(upload_router)
templates = Jinja2Templates(directory="app/templates")
require_admin = RequireAdmin()


@router.get("/login")
async def login_page(request: Request):
    if settings.admin_password and request.session.get("is_admin"):
        return RedirectResponse("/manage", status_code=302)
    return templates.TemplateResponse(request, "admin/login.html", {"error": None})


@router.post("/login")
async def login(
    request: Request,
    admin_id: str = Form(...),
    password: str = Form(...),
):
    if not settings.admin_password:
        return templates.TemplateResponse(
            request, "admin/login.html",
            {"error": "관리자 로그인이 설정되지 않았습니다."}, status_code=503,
        )
    id_ok = hmac.compare_digest(admin_id.encode(), settings.admin_id.encode())
    pw_ok = hmac.compare_digest(password.encode(), settings.admin_password.encode())

    if id_ok and pw_ok:
        request.session.clear()
        request.session["is_admin"] = True
        return RedirectResponse("/manage", status_code=302)

    return templates.TemplateResponse(
        request, "admin/login.html", {"error": "아이디 또는 비밀번호가 올바르지 않습니다."}, status_code=401
    )


@router.post("/logout")
async def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/manage/login", status_code=302)


@router.get("")
async def dashboard(request: Request, _=Depends(require_admin)):
    return templates.TemplateResponse(request, "admin/dashboard.html", {})


@router.get("/photos")
async def photo_list(request: Request, _=Depends(require_admin), db: AsyncSession = Depends(get_db)):
    photos = await get_all_photos_admin(db)
    return templates.TemplateResponse(request, "admin/photos.html", {"photos": photos})


@router.get("/photos/{photo_id}/edit")
async def edit_page(photo_id: int, request: Request, _=Depends(require_admin), db: AsyncSession = Depends(get_db)):
    photo = await get_photo(photo_id, db)
    if not photo:
        return RedirectResponse("/manage/photos", status_code=302)
    return templates.TemplateResponse(request, "admin/edit.html", {"photo": photo, "success": None, "error": None})


@router.post("/photos/{photo_id}/edit")
async def edit_photo(
    photo_id: int,
    request: Request,
    title: str = Form(""),
    description: str = Form(""),
    location: str = Form(""),
    camera: str = Form(""),
    lens: str = Form(""),
    focal_length: str = Form(""),
    aperture: str = Form(""),
    shutter_speed: str = Form(""),
    iso: str = Form(""),
    taken_at: str = Form(""),
    is_published: str = Form(""),
    ai_tags: str = Form(""),
    latitude: str = Form(""),
    longitude: str = Form(""),
    _=Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    data = {
        "title": title, "description": description, "location": location,
        "camera": camera, "lens": lens, "focal_length": focal_length, "aperture": aperture,
        "shutter_speed": shutter_speed, "iso": iso,
        "taken_at": taken_at, "is_published": is_published,
        "ai_tags": ai_tags,
        "latitude": latitude, "longitude": longitude,
    }
    try:
        photo = await update_photo(photo_id, data, db)
    except InvalidPhoto as exc:
        return templates.TemplateResponse(
            request, "admin/edit.html",
            {"photo": await get_photo(photo_id, db), "submitted": data, "error": str(exc)},
            status_code=exc.status_code,
        )
    if not photo:
        return RedirectResponse("/manage/photos", status_code=303)
    return templates.TemplateResponse(
        request, "admin/edit.html",
        {"photo": photo, "success": "저장됐습니다.", "error": None}
    )


@router.post("/photos/{photo_id}/delete")
async def delete_photo_route(
    photo_id: int,
    _=Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    await delete_photo(photo_id, db)
    return RedirectResponse("/manage/photos", status_code=302)


@router.post("/photos/{photo_id}/regenerate-tags")
async def regenerate_photo_tags(
    photo_id: int,
    request: Request,
    _=Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    from pathlib import Path
    import tempfile
    import httpx
    from app.ai.tagger import generate_tags

    logger.info("[REGENERATE TAGS] 시작 - photo_id: %d", photo_id)

    photo = await get_photo(photo_id, db)
    if not photo:
        logger.warning("[REGENERATE TAGS] 실패 - DB에 존재하지 않는 사진입니다. photo_id: %d", photo_id)
        return RedirectResponse("/manage/photos", status_code=302)

    # 1. 파일 경로 확인 및 이미지 분석 준비
    storage_path = Path(settings.storage_path)
    local_orig_path = storage_path / "originals" / photo.filename

    tmp_path = None
    tags = []

    try:
        if local_orig_path.exists():
            logger.info("[REGENERATE TAGS] 로컬 원본 파일 발견. 경로: %s", local_orig_path)
            tags = await generate_tags(local_orig_path)
        else:
            # R2 등 리모트 스토리지 사용 중으로 인해 로컬 파일이 없는 경우,
            # photo.storage_url로부터 이미지를 임시 Fetch하여 분석합니다.
            url = photo.storage_url
            logger.info("[REGENERATE TAGS] 로컬 파일 없음 -> 리모트 스토리지 URL에서 Fetch 시도: %s", url)
            async with httpx.AsyncClient(timeout=20) as client:
                resp = await client.get(url)
                resp.raise_for_status()
                image_bytes = resp.content

            with tempfile.NamedTemporaryFile(suffix=Path(photo.filename).suffix, delete=False) as tmp:
                tmp.write(image_bytes)
                tmp_path = Path(tmp.name)

            logger.info("[REGENERATE TAGS] 리모트 이미지 Fetch 성공. 크기: %d bytes. 임시 경로: %s", len(image_bytes), tmp_path)
            tags = await generate_tags(tmp_path)

        if tags:
            photo.ai_tags = tags
            await db.commit()
            await db.refresh(photo)
            logger.info("[REGENERATE TAGS] 성공 - 태그가 데이터베이스에 반영되었습니다. photo_id: %d, 태그: %r", photo_id, tags)
            success_msg = "AI 태그가 성공적으로 재생성되었습니다."
            error_msg = None
        else:
            logger.warning("[REGENERATE TAGS] AI 분석 완료되었으나 태그가 빈 값으로 반환되었습니다. photo_id: %d", photo_id)
            success_msg = None
            error_msg = "Gemini AI 태그 재생성에 실패했습니다. API 키 및 모델 설정을 확인하세요."

    except Exception as e:
        logger.error("[REGENERATE TAGS] 예외 에러 발생 - photo_id: %d, 에러: %s", photo_id, e, exc_info=True)
        success_msg = None
        error_msg = f"태그 재생성 중 에러가 발생했습니다: {e}"
    finally:
        if tmp_path and tmp_path.exists():
            try:
                tmp_path.unlink(missing_ok=True)
                logger.info("[REGENERATE TAGS] 임시 격리 이미지 파일 삭제 완료. 경로: %s", tmp_path)
            except Exception as clean_err:
                logger.warning("[REGENERATE TAGS] 임시 이미지 정리 오류: %s", clean_err)

    return templates.TemplateResponse(
        request,
        "admin/edit.html",
        {"photo": photo, "success": success_msg, "error": error_msg},
    )
