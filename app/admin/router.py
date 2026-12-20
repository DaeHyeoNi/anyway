import hmac
import logging

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import JSONResponse, RedirectResponse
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
from app.photos.tagging import check_tag_snapshot, save_tags, tags_for_photo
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
    message = "사진 또는 태그가 변경됐습니다. 최신 내용을 확인한 뒤 다시 시도해 주세요."
    if "application/json" in request.headers.get("accept", ""):
        return JSONResponse({"error": message}, status_code=409)
    return templates.TemplateResponse(
        request,
        "admin/photos.html",
        {
            "photos": await get_all_photos_admin(db),
            "error": message,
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


@router.post("/photos/{photo_id}/tags")
async def edit_photo_tags(
    photo_id: int,
    request: Request,
    filename: str = Form(...),
    previous_tags: str = Form(...),
    ai_tags: str = Form(""),
    _=Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    tags = [tag.strip() for tag in ai_tags.split(",") if tag.strip()]
    return await _change_photo_tags(
        photo_id, request, db, filename, previous_tags, list(dict.fromkeys(tags))
    )


@router.post("/photos/{photo_id}/regenerate-tags")
async def regenerate_photo_tags(
    photo_id: int,
    request: Request,
    filename: str | None = Form(None),
    previous_tags: str | None = Form(None),
    _=Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    return await _change_photo_tags(photo_id, request, db, filename, previous_tags)


async def _change_photo_tags(
    photo_id: int,
    request: Request,
    db: AsyncSession,
    filename: str | None,
    previous_tags: str | None,
    manual: list[str] | None = None,
):
    success = None
    error = None
    try:
        photo = await get_photo(photo_id, db, expected_filename=filename)
        if not photo:
            return RedirectResponse("/manage/photos", status_code=303)
        check_tag_snapshot(previous_tags, photo)
        if manual is None:
            # 외부 응답을 기다리는 동안 DB 연결을 반환한다.
            await db.commit()
            tags = await tags_for_photo(photo)
        else:
            tags = manual
        if tags or manual is not None:
            await save_tags(db, photo, tags)
            success = (
                "AI 태그가 재생성되었습니다."
                if manual is None
                else "태그를 저장했습니다."
            )
        else:
            error = "태그를 생성하지 못했습니다. 사진과 Gemini 설정을 확인해 주세요."
    except StaleDataError:
        return await _photo_conflict(request, db)
    except Exception as exc:
        logger.warning("태그 변경 실패 (id=%d, %s)", photo_id, type(exc).__name__)
        await db.rollback()
        photo = await get_photo(photo_id, db)
        if not photo:
            return RedirectResponse("/manage/photos", status_code=303)
        error = "태그를 변경하지 못했습니다. 잠시 후 다시 시도해 주세요."

    if "application/json" in request.headers.get("accept", ""):
        if error:
            return JSONResponse({"error": error}, status_code=503)
        return {"ai_tags": tags, "success": success}
    return templates.TemplateResponse(
        request, "admin/edit.html", {"photo": photo, "success": success, "error": error}
    )
