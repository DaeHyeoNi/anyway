import logging
import secrets

from pydantic import PositiveInt, model_validator
from pydantic_settings import BaseSettings

_logger = logging.getLogger(__name__)


class Settings(BaseSettings):
    app_name: str = "anyway"
    debug: bool = False

    database_url: str = "sqlite+aiosqlite:///./anyway.db"

    storage_path: str = "storage"
    thumb_size: tuple[int, int] = (800, 800)
    max_upload_bytes: PositiveInt = 100_000_000
    max_photo_pixels: PositiveInt = 80_000_000

    # Admin 인증
    admin_id: str = "admin"
    admin_password: str = ""
    secret_key: str = ""

    gemini_api_key: str = ""
    gemini_model: str = "gemini-helium"

    openai_api_key: str = ""

    # Cloudflare R2 (optional)
    r2_endpoint: str = ""
    r2_access_key: str = ""
    r2_secret_key: str = ""
    r2_bucket: str = ""
    r2_public_url: str = ""  # e.g. https://media.daehyeoni.dev

    model_config = {"env_file": ".env", "extra": "ignore"}

    @model_validator(mode="after")
    def _check_admin_settings(self) -> "Settings":
        if self.secret_key.strip() in {
            "",
            "change-me-in-production",
            "change-me-to-random-32-chars",
        }:
            self.secret_key = secrets.token_urlsafe(32)
            _logger.warning(
                "임시 세션 키를 사용합니다. 재시작 후 로그인을 유지하려면 SECRET_KEY를 설정하세요."
            )
        if self.admin_password == "your_password":
            self.admin_password = ""
        if not self.admin_password:
            _logger.warning(
                "ADMIN_PASSWORD가 설정되지 않아 관리자 로그인을 비활성화했습니다."
            )
        return self


settings = Settings()
