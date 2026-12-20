"""Nominatim 지명 조회. 한 프로세스에서 요청을 직렬화하고 같은 결과를 재사용한다."""

import asyncio
import logging
from collections import OrderedDict
from time import monotonic

import httpx

from app.photos.validation import coordinates

logger = logging.getLogger(__name__)
_headers = {
    "User-Agent": "anyway-photo-site/1.0 (daehyeoni.dev)",
    "Accept-Language": "en",
}
_gate = asyncio.Lock()
_next_request = 0.0
_cache = OrderedDict()


async def _lookup(endpoint: str, **params):
    global _next_request
    key = endpoint, tuple(params.items())
    async with _gate:
        now = monotonic()
        if key in _cache:
            expiry, data = _cache[key]
            if expiry > now:
                _cache.move_to_end(key)
                return data
        if _next_request > now:
            await asyncio.sleep(_next_request - now)
        _next_request = monotonic() + 1
        try:
            async with httpx.AsyncClient(timeout=5) as client:
                response = await client.get(
                    f"https://nominatim.openstreetmap.org/{endpoint}",
                    params={"format": "json", **params},
                    headers=_headers,
                )
                response.raise_for_status()
                data = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            logger.warning("지명 조회 실패 (%s, %s)", endpoint, type(exc).__name__)
            return None
        _cache[key] = (monotonic() + 3600, data)
        if len(_cache) > 128:
            _cache.popitem(last=False)
        return data


async def reverse_geocode(lat: float, lon: float) -> str | None:
    # 도시명 조회에만 반올림한 좌표를 사용한다. DB와 지도에는 원래 값을 유지한다.
    data = await _lookup("reverse", lat=round(lat, 3), lon=round(lon, 3), zoom=10)
    if not isinstance(data, dict) or not isinstance(data.get("address"), dict):
        return None
    address = data["address"]
    parts = [
        address.get("city")
        or address.get("town")
        or address.get("village")
        or address.get("county"),
        address.get("state"),
        address.get("country"),
    ]
    return (
        ", ".join(dict.fromkeys(p for p in parts if isinstance(p, str) and p)) or None
    )


async def forward_geocode(location: str) -> tuple[float, float] | None:
    data = await _lookup("search", q=location.strip(), limit=1)
    if not isinstance(data, list) or not data or not isinstance(data[0], dict):
        return None
    try:
        return coordinates(str(data[0].get("lat")), str(data[0].get("lon")))
    except ValueError:
        return None
