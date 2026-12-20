import logging
from pathlib import Path

import httpx
from PIL import Image

from app.photos.metadata import extract_exif as extract_exif

logger = logging.getLogger(__name__)


async def reverse_geocode(lat: float, lon: float) -> str | None:
    """위경도 → 지명 (Nominatim 무료 API)"""
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            resp = await client.get(
                "https://nominatim.openstreetmap.org/reverse",
                params={"lat": lat, "lon": lon, "format": "json", "zoom": 10},
                headers={"User-Agent": "anyway-photo-site/1.0 (daehyeoni.dev)", "Accept-Language": "en"},
            )
            resp.raise_for_status()
            data = resp.json()
            logger.debug("Nominatim response for (%s, %s): %s", lat, lon, data)
            if "error" in data:
                logger.warning("Nominatim error: %s", data["error"])
                return None
            addr = data.get("address", {})
            parts = [
                addr.get("city") or addr.get("town") or addr.get("village") or addr.get("county"),
                addr.get("state"),
                addr.get("country"),
            ]
            result = ", ".join(p for p in parts if p) or None
            logger.info("reverse_geocode (%s, %s) → %s", lat, lon, result)
            return result
    except Exception as e:
        logger.warning("reverse_geocode failed for (%s, %s): %s", lat, lon, e)
        return None


async def forward_geocode(location: str) -> tuple[float, float] | None:
    """지명 → 위경도 (Nominatim)"""
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            resp = await client.get(
                "https://nominatim.openstreetmap.org/search",
                params={"q": location, "format": "json", "limit": 1},
                headers={"User-Agent": "anyway-photo-site/1.0 (daehyeoni.dev)", "Accept-Language": "en"},
            )
            resp.raise_for_status()
            data = resp.json()
            if not data:
                logger.warning("forward_geocode no result for: %s", location)
                return None
            lat = float(data[0]["lat"])
            lon = float(data[0]["lon"])
            logger.info("forward_geocode %r → (%s, %s)", location, lat, lon)
            return lat, lon
    except Exception as e:
        logger.warning("forward_geocode failed for %r: %s", location, e)
        return None


def extract_color_palette(image_path: Path, n: int = 5) -> list[str]:
    """대표 색상 n개를 HEX 문자열로 반환"""
    try:
        with Image.open(image_path) as img:
            img = img.convert("RGB").resize((150, 150))
            result = img.quantize(colors=n, method=Image.Quantize.MEDIANCUT)
            palette_rgb = result.getpalette()[:n * 3]
            colors = []
            for i in range(0, len(palette_rgb), 3):
                r, g, b = palette_rgb[i], palette_rgb[i + 1], palette_rgb[i + 2]
                colors.append(f"#{r:02x}{g:02x}{b:02x}")
            return colors
    except Exception:
        return []
