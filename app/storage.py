import asyncio
import logging
from functools import lru_cache
from pathlib import Path

import boto3
from botocore.exceptions import ClientError
from pydantic import AnyHttpUrl, ValidationError

from app.config import settings

logger = logging.getLogger(__name__)


def public_base_url() -> str | None:
    """파일 키를 덧붙일 수 있는 공개 저장소 주소만 사용한다."""
    value = settings.r2_public_url
    if not value.startswith(("http://", "https://")) or any(c.isspace() for c in value):
        return None
    try:
        parsed = AnyHttpUrl(value)
    except ValidationError:
        return None
    if (
        parsed.username
        or parsed.password
        or parsed.query is not None
        or parsed.fragment is not None
    ):
        return None
    return str(parsed).rstrip("/")


def is_r2_enabled() -> bool:
    return bool(
        settings.r2_endpoint
        and settings.r2_access_key
        and settings.r2_secret_key
        and settings.r2_bucket
        and public_base_url()
    )


@lru_cache(maxsize=1)
def _get_client():
    return boto3.client(
        "s3",
        endpoint_url=settings.r2_endpoint,
        aws_access_key_id=settings.r2_access_key,
        aws_secret_access_key=settings.r2_secret_key,
        region_name="auto",
    )


def _upload_sync(key: str, path: Path, content_type: str) -> None:
    with path.open("rb") as stream:
        _get_client().put_object(
            Bucket=settings.r2_bucket, Key=key, Body=stream, ContentType=content_type
        )


def _delete_sync(key: str) -> None:
    try:
        _get_client().delete_object(Bucket=settings.r2_bucket, Key=key)
    except ClientError as exc:
        logger.warning("R2 삭제 실패 (%s)", exc.response["Error"]["Code"])
        raise


async def upload_file(key: str, path: Path, content_type: str) -> str:
    """R2에 파일 업로드 후 public URL 반환"""
    public = public_base_url()
    if not public:
        raise ValueError("R2 공개 주소를 확인해 주세요.")
    await asyncio.to_thread(_upload_sync, key, path, content_type)
    return f"{public}/{key}"


async def delete_file(key: str) -> None:
    await asyncio.to_thread(_delete_sync, key)
