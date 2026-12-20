# anyway 작업 지침

새 대화를 시작할 때 **반드시 [PROGRESS.md](PROGRESS.md)를 먼저 읽고** 프로젝트 현황을 확인하세요. 로컬 실행, 휴대폰에서 원본을 선택하는 방법, 설정과 운영 절차는 [README.md](README.md)를 참조하세요.

## 개발과 검증

- Python 3.12, uv, FastAPI, SQLAlchemy async, SQLite, Alembic을 사용합니다. 프로젝트 루트에서 실행합니다.
- 기존 DB와 사진은 원본을 보존하고 복사본 또는 별도의 개발 경로를 사용하세요. `.env`, SQLite 파일과 저널, 사진, 좌표, 인증 정보를 커밋하지 않습니다.
- 설정은 `app/config.py`에서 읽습니다. `.env.example`의 경로는 컨테이너 기준입니다. `PORT` 등 앱 외 설정은 무시합니다.
- 기본 검사는 임시 저장소와 메모리 DB를 사용합니다. `tests/browser_upload.py`는 Playwright를 추가해 별도로 실행합니다. 실제 Gemini·R2 호출 없이 실패 경로도 검증합니다.

```sh
uv sync --frozen
uv run --frozen uvicorn app.main:app --reload --port 8080
uv run --frozen pytest -q
uv run --frozen ruff check app tests scripts debug_gps.py
uv run --frozen --with playwright==1.59.0 python -m pytest -q tests/browser_upload.py
```

## 요청 흐름

시스템 Nginx가 호스트의 `127.0.0.1:PORT`로 요청을 전달합니다. 컨테이너 안에서는 Uvicorn이 8080 포트에서 `app.main:app`을 실행합니다.

| 경로 | 담당 코드 |
|---|---|
| `/`, `/static/` | `app/main.py`와 `app/views.py` |
| `/storage/originals/`, `/storage/thumbnails/` | `app/photos/media.py` |
| `/photos/`, `/photos/map`, `/photos/{id}`, `/photos/{id}/data` | `app/photos/router.py`와 `service.py` |
| `/manage`, 로그인, 목록, 수정, 삭제, 태그 재생성 | `app/admin/router.py` |
| `/manage/photos/exif`, `/manage/photos/upload` | `app/admin/uploads.py` |
| `/tools/`, `/tools/calc` | `app/tools/router.py` |

`RequireAdmin`은 세션과 관리자 설정을 확인합니다. 미인증 시 의존성이 `HTTPException`으로 로그인 페이지에 302 리다이렉트를 보냅니다.

## 업로드 변경 시 지켜야 할 동작

1. `static/js/photo-upload.js`는 선택한 File을 그대로 유지합니다. 사진·파일 선택과 드롭을 같은 목록에 연결하고 사진별 `upload_id`를 재시도 동안 유지합니다. 자바스크립트가 없어도 기본 multipart 폼을 제출할 수 있습니다.
2. 한 장 선택 시 JPEG와 PNG는 최대 256 KiB의 앞부분을 먼저 읽습니다. 다른 형식은 4 MiB가 넘으면 요청 시에만 미리 읽습니다. 미리보기 실패와 GPS 부재를 구분하고 사용자가 편집한 값을 덮지 않습니다.
3. `app/photos/images.py`에서 원본 스트림의 실제 형식, 크기와 픽셀 수를 검사합니다. 단일 사진 ZIP은 임시 스트림에서만 풉니다. 원본의 바이트는 보존하고 회전과 투명도를 처리한 JPEG 썸네일을 만듭니다.
4. `app/photos/metadata.py`는 Pillow와 pillow-heif를 사용합니다. GPS 한 축이 0인 경우도 유효합니다. 두 축이 모두 0인 EXIF는 누락으로 취급합니다. `validation.py`는 수동 좌표, 날짜와 ISO를 검사합니다.
5. `app/photos/uploads.py`에서 원본과 썸네일을 로컬에 먼저 보관하고 DB에 기록합니다. 커밋 결과가 불확실하면 새 연결로 저장 여부를 확인합니다. 확인할 수 없으면 로컬과 R2 사본 모두 보존합니다. 같은 선택을 재시도하면 이미 저장된 사진을 반환합니다.
6. `process_photo_pipeline`은 FastAPI BackgroundTasks에서 색상, 지명, Gemini 태그, R2 이전을 처리합니다. `transfer.py`는 파일 두 개와 DB URL 두 개를 함께 다룹니다. 실패 시 로컬 사진을 유지합니다. 오래 걸리는 작업은 SQLite가 삭제된 사진 ID를 재사용할 수 있으므로 파일명도 대조합니다.
7. `geocoding.py`는 Nominatim 요청 간격과 캐시를 관리합니다. `app/ai/tagger.py`는 EXIF가 없는 JPEG만 전송합니다. `app/photos/tagging.py`는 재생성할 때 썸네일을 우선 사용합니다.
8. 일반 편집에서는 `ai_tags`를 쓰지 않습니다. 자동 태깅은 새 업로드 후처리에서만 수행합니다. 초기값 `NULL`과 직접 비운 배열 `[]`을 구분합니다. 직접 저장과 AI 재생성은 각각 `/tags`, `/regenerate-tags`에서 처리하고 사진 ID, 파일명과 이전 태그가 모두 일치할 때만 변경합니다.

## 갤러리

공개 사진만 목록, 상세, 지도와 JSON에 노출합니다. 로컬 사진 경로에서는 공개 여부와 관리자 세션을 확인한 뒤 파일을 제공하거나 이전된 CDN 주소로 연결합니다. 외부 공개 CDN의 직접 접근 권한은 해당 저장소에서 관리합니다.

나라명은 지명의 마지막 쉼표 뒤에서, 태그는 JSON 배열의 개별 값에서 찾습니다. HTMX로 필터와 그리드를 함께 교체하고 Alpine.js가 팝업을 엽니다. 지도 마커에는 HTML 템플릿의 노드를 연결합니다.

## 데이터와 운영

모델을 바꿀 때 `app/photos/models.py`를 수정하고 개발 DB에서 아래 명령을 사용합니다. 생성된 `migrations/versions/`의 변경 내용을 검토하고 관련 코드와 함께 커밋하세요.

```sh
uv run --frozen alembic revision --autogenerate -m "설명"
uv run --frozen alembic upgrade head
uv run --frozen alembic check
```

- `debug_gps.py <이미지경로>`는 좌표를 출력하고 지명 서비스에 요청합니다. 로그에 개인 사진 정보가 남을 수 있습니다.
- `scripts/geocode_locations.py`는 지명으로 좌표를 찾아 DB를 갱신합니다. `scripts/migrate_to_r2.py`는 로컬 파일을 R2로 복사하고 DB의 URL을 바꿉니다. 두 스크립트 모두 실제 데이터를 변경합니다.
- 서버의 `./deploy.sh`는 Git에서 변경을 받은 뒤 Compose 이미지를 다시 빌드합니다. `./restart.sh`는 기존 이미지를 재시작합니다. `./log.sh`는 최근 로그를 표시하고 새 출력을 따라갑니다.
