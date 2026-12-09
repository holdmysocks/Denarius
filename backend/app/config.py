from functools import lru_cache
from typing import Optional
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    DATABASE_URL: str
    # HS256 security depends entirely on this value being high entropy. 32
    # characters is the minimum accepted here; the generated deployment secret
    # is 64 hexadecimal characters.
    JWT_SECRET: str = Field(min_length=32)
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 15
    REFRESH_TOKEN_EXPIRE_DAYS: int = 30
    ENVIRONMENT: str = "production"
    ALLOWED_ORIGINS: str = "http://localhost:9723"
    BACKUP_RETAIN_DAYS: int = 30
    POSTGRES_USER: Optional[str] = None
    POSTGRES_PASSWORD: Optional[str] = None
    POSTGRES_DB: Optional[str] = None
    POSTGRES_HOST: str = "postgres"
    # Contact for push services (Apple, Google, Mozilla), sent in each Web
    # Push request as the VAPID spec requires: "mailto:you@example.com" or
    # "https://your.host". Empty means "mailto:" plus the first admin's email.
    VAPID_SUBJECT: str = ""
    # Receipt images live here; in Docker this is the denarius_receipts volume.
    RECEIPTS_DIR: str = "/app/receipts"
    # Capped by nginx: nginx/nginx.conf sets client_max_body_size 20M for /api/,
    # and a multipart upload is slightly larger than the file it carries, so 19
    # is the largest value that still reaches the backend. Raise both together.
    RECEIPT_MAX_UPLOAD_MB: int = Field(default=15, ge=1, le=19)
    # Tesseract language packs to use, "+"-separated (e.g. "eng+spa"). Each one
    # must be installed in the backend image (tesseract-ocr-<lang>).
    RECEIPT_OCR_LANGUAGES: str = "eng"

    @property
    def allowed_origins_list(self) -> list[str]:
        return [o.strip() for o in self.ALLOWED_ORIGINS.split(",")]


@lru_cache
def get_settings() -> Settings:
    return Settings()
