import asyncio
import json
import logging
import re
from datetime import date
from functools import lru_cache
from io import BytesIO
from pathlib import Path
from typing import BinaryIO

from google import genai
from google.genai import types
from PIL import Image, ImageOps

from app.config import settings

logger = logging.getLogger(__name__)


@lru_cache(maxsize=1)
def _get_client() -> genai.Client:
    return genai.Client(
        api_key=settings.gemini_api_key, http_options=types.HttpOptions(timeout=30_000)
    )


def _get_system_prompt() -> str:
    return f"""You are a photography tagging assistant. Today is {date.today()}.
Analyze the provided photo and return a JSON array of lowercase English tags.

Rules:
- Return a JSON array of lowercase English tags describing the image.
- Use only information visible in the image — no inference or fabrication
- Include: subject, mood, lighting, season, weather, location type if identifiable
- Generate between 8 and 15 tags per image, all in lowercase English."""


def _tag_image(source: Path | BinaryIO) -> bytes:
    """EXIF·GPS를 제외한 작은 JPEG만 태깅 서비스에 보낸다."""
    with Image.open(source) as image:
        image.thumbnail((1024, 1024), Image.Resampling.LANCZOS)
        preview = ImageOps.exif_transpose(image).convert("RGB")
        preview.info.clear()
        buf = BytesIO()
        preview.save(buf, "JPEG", quality=85)
        return buf.getvalue()


def _parse_tags(response: types.GenerateContentResponse) -> list[str]:
    values = response.parsed
    if not isinstance(values, list):
        # 구형 모델이 마크다운이나 설명을 덧붙이는 경우도 허용한다.
        match = re.search(r"\[.*\]", response.text or "", re.DOTALL)
        if not match:
            return []
        try:
            values = json.loads(match.group())
        except json.JSONDecodeError:
            return []
    tags = (tag.strip().lower() for tag in values if isinstance(tag, str))
    return list(dict.fromkeys(tag for tag in tags if tag))[:15]


async def generate_tags(image_path: Path | BinaryIO) -> list[str]:
    if not settings.gemini_api_key:
        return []

    model = settings.gemini_model
    thinking = None
    if model == "gemini-helium":
        thinking = types.ThinkingConfig(thinking_level=types.ThinkingLevel.MINIMAL)

    try:
        image = await asyncio.to_thread(_tag_image, image_path)
        async with asyncio.timeout(45):
            response = await _get_client().aio.models.generate_content(
                model=model,
                contents=types.Part.from_bytes(data=image, mime_type="image/jpeg"),
                config=types.GenerateContentConfig(
                    system_instruction=_get_system_prompt(),
                    response_mime_type="application/json",
                    response_schema=list[str],
                    thinking_config=thinking,
                ),
            )
        return _parse_tags(response)
    except Exception as exc:
        logger.warning("Gemini 태깅 실패 (%s, %s)", model, type(exc).__name__)
        return []
