import hmac
import logging

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import RedirectResponse
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.exc import StaleDataError

from app.admin.uploads import router as upload_router
from app.auth.deps import RequireAdmin, has_admin_session
from app.config import settings
from app.database import get_db
from app.photos.service import (
    delete_photo,
    get_all_photos_admin,
    get_photo,
    update_photo,
)
from app.photos.tagging import tags_for_photo
from app.photos.validation import InvalidPhoto
from app.views import templates

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/manage", tags=["admin"])
router.include_router(upload_router)
require_admin = RequireAdmin()


@router.get("/login")
async def login_page(request: Request):
    if has_admin_session(request):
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
            request,
            "admin/login.html",
            {"error": "관리자 로그인이 설정되지 않았습니다."},
            status_code=503,
        )
    id_ok = hmac.compare_digest(admin_id.encode(), settings.admin_id.encode())
    pw_ok = hmac.compare_digest(password.encode(), settings.admin_password.encode())

    if id_ok and pw_ok:
        request.session.clear()
        request.session["is_admin"] = True
        return RedirectResponse("/manage", status_code=302)

    return templates.TemplateResponse(
        request,
        "admin/login.html",
        {"error": "아이디 또는 비밀번호가 올바르지 않습니다."},
        status_code=401,
    )


@router.post("/logout")
async def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/manage/login", status_code=302)


@router.get("")
async def dashboard(request: Request, _=Depends(require_admin)):
    return templates.TemplateResponse(request, "admin/dashboard.html", {})


@router.get("/photos")
async def photo_list(
    request: Request, _=Depends(require_admin), db: AsyncSession = Depends(get_db)
):
    photos = await get_all_photos_admin(db)
    return templates.TemplateResponse(request, "admin/photos.html", {"photos": photos})


async def _photo_conflict(request: Request, db: AsyncSession):
    await db.rollback()
    return templates.TemplateResponse(
        request,
        "admin/photos.html",
        {
            "photos": await get_all_photos_admin(db),
            "error": "사진 목록이 변경됐습니다. 작업할 사진을 다시 선택해 주세요.",
        },
        status_code=409,
    )


@router.get("/photos/{photo_id}/edit")
async def edit_page(
    photo_id: int,
    request: Request,
    _=Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    photo = await get_photo(photo_id, db)
    if not photo:
        return RedirectResponse("/manage/photos", status_code=302)
    return templates.TemplateResponse(
        request, "admin/edit.html", {"photo": photo, "success": None, "error": None}
    )


@router.post("/photos/{photo_id}/edit")
async def edit_photo(
    photo_id: int,
    request: Request,
    filename: str | None = Form(None),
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
        "title": title,
        "description": description,
        "location": location,
        "camera": camera,
        "lens": lens,
        "focal_length": focal_length,
        "aperture": aperture,
        "shutter_speed": shutter_speed,
        "iso": iso,
        "taken_at": taken_at,
        "is_published": is_published,
        "ai_tags": ai_tags,
        "latitude": latitude,
        "longitude": longitude,
    }
    try:
        photo = await update_photo(photo_id, data, db, expected_filename=filename)
    except StaleDataError:
        return await _photo_conflict(request, db)
    except InvalidPhoto as exc:
        return templates.TemplateResponse(
            request,
            "admin/edit.html",
            {
                "photo": await get_photo(photo_id, db),
                "submitted": data,
                "error": str(exc),
            },
            status_code=exc.status_code,
        )
    if not photo:
        return RedirectResponse("/manage/photos", status_code=303)
    return templates.TemplateResponse(
        request,
        "admin/edit.html",
        {"photo": photo, "success": "저장됐습니다.", "error": None},
    )


@router.post("/photos/{photo_id}/delete")
async def delete_photo_route(
    photo_id: int,
    request: Request,
    filename: str | None = Form(None),
    _=Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    try:
        await delete_photo(photo_id, db, expected_filename=filename)
    except StaleDataError:
        return await _photo_conflict(request, db)
    except InvalidPhoto as exc:
        error, status = str(exc), exc.status_code
    except Exception as exc:
        logger.warning("사진 삭제 실패 (id=%d, %s)", photo_id, type(exc).__name__)
        await db.rollback()
        error, status = "사진 삭제를 완료하지 못했습니다. 저장소를 확인해 주세요.", 503
    else:
        return RedirectResponse("/manage/photos", status_code=302)
    return templates.TemplateResponse(
        request,
        "admin/photos.html",
        {"photos": await get_all_photos_admin(db), "error": error},
        status_code=status,
    )


@router.post("/photos/{photo_id}/regenerate-tags")
async def regenerate_photo_tags(
    photo_id: int,
    request: Request,
    filename: str | None = Form(None),
    _=Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    success = None
    error = None
    try:
        photo = await get_photo(photo_id, db, expected_filename=filename)
        if not photo:
            return RedirectResponse("/manage/photos", status_code=303)
        tags = await tags_for_photo(photo)
        if tags:
            photo.ai_tags = tags
            await db.commit()
            success = "AI 태그가 재생성되었습니다."
        else:
            error = "태그를 생성하지 못했습니다. 사진과 Gemini 설정을 확인해 주세요."
    except StaleDataError:
        return await _photo_conflict(request, db)
    except Exception as exc:
        logger.warning("태그 재생성 실패 (id=%d, %s)", photo_id, type(exc).__name__)
        await db.rollback()
        photo = await get_photo(photo_id, db)
        if not photo:
            return RedirectResponse("/manage/photos", status_code=303)
        error = "태그를 변경하지 못했습니다. 잠시 후 다시 시도해 주세요."

    return templates.TemplateResponse(
        request, "admin/edit.html", {"photo": photo, "success": success, "error": error}
    )
