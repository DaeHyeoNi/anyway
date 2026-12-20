"""업로드와 사진 편집 폼이 공유하는 입력 검사."""

from datetime import date, datetime, time


class InvalidPhoto(ValueError):
    def __init__(self, message: str, status_code: int = 422):
        super().__init__(message)
        self.status_code = status_code


def with_date(value: str, original: datetime | None) -> datetime:
    """날짜만 입력하는 폼에서 EXIF의 시·분·초를 보존한다."""
    try:
        day = date.fromisoformat(value)
    except ValueError as exc:
        raise InvalidPhoto("촬영일을 확인해 주세요.") from exc
    return datetime.combine(day, original.time() if original else time.min)


def coordinates(latitude: str, longitude: str) -> tuple[float, float] | None:
    if not latitude.strip() and not longitude.strip():
        return None
    try:
        lat, lon = float(latitude), float(longitude)
    except ValueError as exc:
        raise InvalidPhoto("위도와 경도를 모두 숫자로 입력해 주세요.") from exc
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise InvalidPhoto("위도는 -90~90, 경도는 -180~180 범위로 입력해 주세요.")
    return lat, lon


def iso_speed(value: str) -> int | None:
    if not value:
        return None
    if (
        value.isascii()
        and value.isdigit()
        and len(value) <= 10
        and 0 < int(value) <= 2**31 - 1
    ):
        return int(value)
    raise InvalidPhoto("ISO를 양의 정수로 입력해 주세요.")
