# anyway 진행 기록

> 새 대화에서는 이 파일부터 확인하세요. 설정과 동작 확인 절차는 [README.md](README.md), 코드별 책임은 [CLAUDE.md](CLAUDE.md)에 있습니다.

## 현황

개인 프로필과 풍경·여행 사진 갤러리, 관리 화면, 도구 모음으로 구성한 [daehyeoni.dev](https://daehyeoni.dev)의 [저장소](https://github.com/DaeHyeoNi/anyway)입니다. 아래 내용은 2026-12-20 기준 저장소의 구현 상태입니다. 서버 배포 여부와 실제 환경 변수는 별도로 확인합니다.

| 영역 | 구성 |
|---|---|
| 서버 | FastAPI, Uvicorn, SQLAlchemy async, Alembic, SQLite |
| 화면 | Jinja2, HTMX, Alpine.js, Tailwind CSS, Leaflet, 업로드 전용 ES 모듈 |
| 파일 | 로컬 저장소와 선택적 Cloudflare R2, 운영 도메인 `media.daehyeoni.dev` |
| 사진 처리 | Pillow, pillow-heif, OpenStreetMap Nominatim, Google Gen AI SDK |
| 배포 | Raspberry Pi, 시스템 Nginx, Docker Compose, uv |
| 분석 | Google Tag Manager |

## 사이트와 데이터

- `/`는 프로필, `/tools/`는 도구 목록입니다. 이전 `/calc/` 주소는 `/tools/calc`로 연결됩니다.
- `/photos/`는 나라와 태그로 필터링한 공개 사진을 표시합니다. `/photos/{id}`는 상세 화면, `/photos/{id}/data`는 팝업용 JSON입니다. `/photos/map`은 위도와 경도가 모두 있는 공개 사진만 표시합니다.
- `/manage`에서 로그인하고 사진을 올리거나 수정·삭제합니다. `/manage/photos/upload`에서 사진과 일반 파일 선택을 구분합니다.
- Alembic 리비전은 `936ae0bfe554`에서 `96ba7619e2a1`까지 적용합니다. 2026-12-20 개선에는 스키마 변경이 없습니다. `photos`에 파일 경로, 공개 여부, 촬영 정보, 위치, 태그와 색상 배열을 보관합니다. `albums`, `album_photos` 모델은 있으나 앨범 화면은 미구현입니다.

## 사진 처리와 운영상 주의점

- 이미지 선택기에 따라 촬영일·기종은 남고 GPS만 누락될 수 있습니다. 파일 선택, 기기 원본 한 장을 담은 ZIP, 직접 좌표 입력을 지원합니다. 실제 휴대폰에서의 보존 여부는 같은 원본으로 비교해야 합니다.
- 사진별 저장과 재시도를 분리했습니다. 미리보기와 실제 저장에서 EXIF를 확인하고 파일과 DB 저장이 끝난 뒤 응답합니다. 이전과 같이 업로드 직후 공개됩니다.
- 위치 조회는 원래 좌표를 보존하며 지명 서비스에 보낼 때만 반올림합니다. Nominatim 호출 간격은 한 프로세스에서 1초 이상입니다. 지명 조회에 실패해도 좌표를 버리지 않습니다.
- Gemini 기본값은 `gemini-helium`과 `minimal`입니다. 서버의 `GEMINI_MODEL`이 우선합니다. 키가 없으면 태깅을 건너뜁니다. 자동 생성은 새 업로드에 한정합니다. 기존 사진에는 태그 저장 또는 AI 재생성을 직접 요청해야 합니다. 재생성이 실패하거나 다른 편집이 먼저 저장되면 최신 DB 값을 유지합니다.
- 원본과 썸네일의 R2 전송 및 DB 주소 변경이 완료돼야 로컬 파일을 정리합니다. 이전 실패나 서버 재시작으로 남은 사진은 복구 스크립트로 옮길 수 있습니다. 기존 로컬 주소는 공개 상태와 세션을 확인하고 새 주소로 연결합니다.
- 후처리와 저장 중 중복 방지는 현재 단일 프로세스를 전제로 합니다. 여러 워커로 늘릴 때는 요청 간격과 동시 저장 제어를 함께 검토합니다.
- 운영 데이터와 개발 데이터는 분리합니다. `.env`, DB, 로컬 사진은 Git과 Docker 빌드 대상에서 제외합니다.

## 이후 검토할 사항

- [ ] TOTP 2단계 인증
- [ ] Mac Mini 이전
- [ ] 앨범과 컬렉션 화면

## 진행 로그

| 날짜 | 내용 |
|---|---|
| 2026-03-27 | 프로젝트 기획 및 Phase 1~3 구현 완료 |
| 2026-03-27 | Phase 4: Docker Compose, Nginx, Raspberry Pi 배포 |
| 2026-03-27 | Cloudflare R2 연동 (media.daehyeoni.dev), 마이그레이션 스크립트 |
| 2026-03-27 | 사진 수정 UI 개선 (섹션 분리, 초점거리, 좌표 입력, 태그 편집) |
| 2026-03-27 | forward geocoding 추가, 나라 필터로 교체, GTM 설치 |
| 2026-03-27 | 업로드 버그 수정 (0 bytes, HEIC 지원), AI 태깅 백그라운드 처리 |
| 2026-12-20 | 모바일 원본 선택과 GPS 확인, 단일 사진 ZIP, 업로드 재시도와 저장 실패 복구 개선 |
| 2026-12-20 | EXIF와 지명 조회 분리, Gemini 태깅과 R2 이전 정리, 관리자·갤러리 오류 수정 |
| 2026-12-20 | 잠금 파일의 보안 업데이트, 격리된 서버 테스트와 Chromium·WebKit 업로드 검증 추가 |
