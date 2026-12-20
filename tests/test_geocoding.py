import asyncio
from collections import OrderedDict
from unittest.mock import AsyncMock

import httpx
import pytest

from app.photos import geocoding as geo


@pytest.fixture
def lookup(monkeypatch):
    request = AsyncMock()
    client = AsyncMock()
    client.__aenter__.return_value.get = request
    monkeypatch.setattr(geo.httpx, "AsyncClient", lambda **kw: client)
    monkeypatch.setattr(geo, "_gate", asyncio.Lock())
    monkeypatch.setattr(geo, "_next_request", 0)
    monkeypatch.setattr(geo, "_cache", OrderedDict())
    return request


def answer(json):
    return httpx.Response(
        200, json=json, request=httpx.Request("GET", "https://test.invalid")
    )


async def test_same_locality_reuses_cached_result_and_limits_requests(
    lookup, monkeypatch
):
    lookup.return_value = answer(
        {"address": {"city": "A", "state": "A", "country": "B"}}
    )
    monkeypatch.setattr(geo, "monotonic", lambda: 42.0)
    delay = AsyncMock()
    monkeypatch.setattr(geo.asyncio, "sleep", delay)
    assert await geo.reverse_geocode(0, 10.12345) == "A, B"
    assert await geo.reverse_geocode(0, 10.12346) == "A, B"
    lookup.assert_awaited_once()
    assert lookup.await_args.kwargs["params"]["lon"] == 10.123
    lookup.return_value = answer([{"lat": "0", "lon": "10.5"}])
    assert await geo.forward_geocode("Example") == (0.0, 10.5)
    delay.assert_awaited_once_with(1.0)


@pytest.mark.parametrize(
    "value", [[], None, {"error": "bad"}, [{"lat": "NaN", "lon": 0}]]
)
async def test_bad_geocoding_data_never_becomes_coordinates(lookup, value):
    lookup.return_value = answer(value)
    assert await geo.forward_geocode("Example") is None


async def test_lookup_failure_does_not_log_private_query(lookup, caplog):
    lookup.side_effect = httpx.ReadTimeout("sensitive query")
    assert await geo.forward_geocode("sensitive query") is None
    assert "sensitive query" not in caplog.text
