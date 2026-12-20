# anyway

[daehyeoni.dev](https://daehyeoni.dev)의 프로필, 사진 갤러리와 개인용 도구를 제공하는 FastAPI 사이트입니다. 사진과 메타데이터는 로컬 저장소와 SQLite만으로도 관리할 수 있습니다.

## 휴대폰에서 촬영 위치가 빠질 때

1. 관리자 화면의 **사진 업로드**에서 **파일에서 선택**을 누르고 기기 저장소의 `DCIM/Camera`에서 원본 한 장을 고릅니다. **사진 선택**은 기존 사진 선택 화면을 엽니다. 실제로 열리는 앱은 기기와 브라우저가 결정합니다.
2. **사진 정보**에서 GPS 유무를 확인합니다. 촬영일과 기종이 있어도 GPS만 빠질 수 있습니다. 큰 파일은 **원본을 보내 촬영 정보 확인**을 눌러 확인할 수 있습니다.
3. 파일에서도 GPS가 빠지면 휴대폰 파일 앱에서 **위치가 남아 있는 원본 한 장**을 ZIP으로 압축하고 **파일에서 선택**으로 올립니다. 암호 없는 일반 ZIP만 지원합니다. 서버에는 안에 있는 사진만 저장됩니다.
4. 원본에 GPS가 없다면 **지도 좌표 직접 입력**에서 촬영한 곳의 위도와 경도를 함께 입력합니다. 직접 입력한 좌표가 우선하며 사진 파일 자체는 그대로 유지합니다.

[Android 사진 선택기](https://developer.android.com/training/data-storage/shared/photo-picker/standard)는 기본적으로 EXIF 위치를 가릴 수 있습니다. [웹 파일 선택기](https://developer.mozilla.org/en-US/docs/Web/API/Window/showOpenFilePicker)는 지원 브라우저의 HTTPS 환경에서 사용하고, 그 밖의 환경에서는 파일 형식 제한이 없는 기본 입력창을 엽니다. 웹사이트는 전달 전에 지워진 GPS를 복원하거나 Google 포토 대신 특정 앱을 강제로 열 수 없습니다.

**공개 범위**를 확인하세요. 업로드하면 사진과 촬영 위치가 공개됩니다. 비공개로 바꾸면 목록, 상세, 지도와 JSON 조회에서 제외되며 로컬 사진 주소는 관리자만 열 수 있습니다. 이미 알려진 공개 R2/CDN 주소는 계속 열릴 수 있고 원본에는 EXIF가 남습니다.

## 로컬 개발

Python 3.12와 [uv](https://docs.astral.sh/uv/)를 사용합니다. 기존 `.env`가 있으면 보존하고, 새 환경에서는 [설정 예시](.env.example)를 참고해 프로젝트 루트에 `.env`를 만듭니다. 예시 파일의 DB와 저장소 경로는 Docker용입니다.

```dotenv
DATABASE_URL=sqlite+aiosqlite:///./anyway-local.db
STORAGE_PATH=./storage
ADMIN_ID=admin
ADMIN_PASSWORD=
SECRET_KEY=
GEMINI_API_KEY=
R2_ENDPOINT=
R2_PUBLIC_URL=
```

- `ADMIN_PASSWORD`에 개발용 비밀번호를 설정해야 관리자 로그인이 가능합니다. `SECRET_KEY`는 `uv run --frozen python -c "import secrets; print(secrets.token_urlsafe(32))"`로 생성할 수 있습니다. 비워두면 프로세스마다 임시 키를 사용합니다.
- DB 경로를 생략하면 기본값은 `./anyway.db`입니다. 보관 중인 DB 원본을 변경하지 않도록 위와 같이 별도 경로를 지정한 뒤 명령을 실행합니다.
- 운영용 Gemini 키와 R2 설정은 로컬 점검에 필요하지 않습니다. GPS가 있으면 미리보기에서도 지명 조회가 발생할 수 있으므로 샘플 사진을 사용하세요.

```sh
uv sync --frozen
uv run --frozen alembic upgrade head
uv run --frozen uvicorn app.main:app --reload --port 8080
```

[사진 목록](http://127.0.0.1:8080/photos/)과 [관리자 로그인](http://127.0.0.1:8080/manage/login)을 엽니다. 갤러리의 지도와 스타일 등 일부 화면 요소는 외부 CDN을 사용합니다.

## 사진 처리

- JPEG, PNG, WebP, HEIC/HEIF를 지원합니다. 기본 제한은 장당 100,000,000바이트, 8천만 픽셀입니다. ZIP과 압축을 푼 사진에 각각 용량 제한을 적용합니다. `MAX_UPLOAD_BYTES`, `MAX_PHOTO_PIXELS`와 Nginx의 `client_max_body_size`를 함께 확인하세요.
- 여러 장을 선택하면 입력한 값은 공통으로 적용하고 빈 항목은 각 사진의 EXIF에서 읽습니다. 한 장씩 전송하므로 오류가 난 파일만 같은 화면에서 재시도할 수 있습니다. 새로 선택하면 새 업로드로 취급합니다.
- 원본과 JPEG 썸네일, DB 기록을 저장한 뒤 성공을 알립니다. 색상 추출, 위치 조회, AI 태그 생성, R2 이전은 뒤에서 실행합니다. HEIC/HEIF 원본은 보관하고 브라우저에는 JPEG를 표시합니다.
- 지명 조회에는 OpenStreetMap Nominatim을 사용합니다. 역지오코딩에는 소수점 셋째 자리로 반올림한 좌표를 보냅니다. 좌표를 비우고 편집 화면에서 지명을 변경하면 입력한 지명으로 좌표를 검색합니다.
- `GEMINI_API_KEY`가 있으면 새로 올린 사진에만 EXIF를 제거한 축소본으로 자동 태그를 생성합니다. 기본 모델은 `gemini-helium`이며 추론 수준을 `minimal`로 설정합니다. `GEMINI_MODEL`로 변경할 수 있습니다. [무료 등급 지원 및 과금 기준](https://aistudio.google.com/docs/models/gemini-helium#pricing)은 사용하는 API 프로젝트에서 확인하세요.
- 기존 사진은 **사진 정보 저장**으로 태그가 바뀌지 않습니다. 직접 편집한 태그는 **태그 저장**으로 반영합니다. **AI 태그 재생성**을 요청하면 성공한 경우에만 기존 태그가 교체됩니다. 처리 중 다른 탭에서 태그를 저장하거나 모두 지웠다면 먼저 저장한 값이 유지됩니다.
- R2 사용 시 `R2_ENDPOINT`, `R2_ACCESS_KEY`, `R2_SECRET_KEY`, `R2_BUCKET`, `R2_PUBLIC_URL`을 설정합니다. 공개 주소는 쿼리나 인증 정보가 없는 CDN 기본 URL이어야 합니다. 두 파일의 전송과 DB 주소 변경이 모두 성공한 후 로컬 사본을 정리합니다. 전송에 실패하면 로컬 경로를 유지하고, 이전이 완료되면 기존 로컬 주소도 새 주소로 연결합니다.

## 검증

기본 테스트는 임시 저장소와 메모리 DB에서 실행됩니다. 브라우저 테스트는 별도 명령으로 실행하며 샘플 파일과 로컬 서버를 사용합니다.

```sh
uv run --frozen pytest -q
uv run --frozen ruff check app tests scripts debug_gps.py
uv run --frozen --with playwright==1.59.0 python -m playwright install chromium webkit
uv run --frozen --with playwright==1.59.0 python -m pytest -q tests/browser_upload.py
```

실제 Android 기기에서는 GPS가 있는 같은 사진을 사진 선택, 파일 선택, ZIP으로 각각 비교합니다. 미리보기와 저장 후 좌표 유무, 촬영일과 기종, 지도 표시를 확인합니다. 에뮬레이션만으로 사진 제공 앱의 위치 처리까지 확인할 수는 없습니다.

## 배포와 복구

1. 서버의 DB와 로컬 사진을 백업하고 `.env` 및 마운트 경로를 확인합니다. Compose는 호스트의 `./anyway.db` **파일**과 `./storage`를 사용합니다. 최초 설치 시 DB 파일을 먼저 준비합니다.
2. 서버에서 `docker compose up -d --build`로 이미지를 갱신합니다. `scripts/start.sh`가 Alembic을 실행하고 8080 포트에서 앱을 시작합니다. 정적 스크립트와 의존성 변경에는 이미지 재빌드가 필요합니다.
3. `docker compose logs app --tail=100`으로 시작 상태를 확인합니다. Nginx의 프록시 포트는 호스트 `PORT`와 일치해야 합니다.
4. 후처리는 프로세스 내부에서 실행하므로 재시작으로 중단될 수 있습니다. R2 설정 복구 후 진행 중인 업로드가 없을 때 `docker compose exec app uv run --no-sync python scripts/migrate_to_r2.py`로 로컬 경로가 남은 사진을 이전할 수 있습니다. 이 명령은 DB 주소를 변경하고 로컬 사본은 보존합니다. 태그는 사진 수정 화면에서 다시 생성할 수 있습니다.

개발 구조와 변경 이력은 [CLAUDE.md](CLAUDE.md)와 [PROGRESS.md](PROGRESS.md)에 정리했습니다.
