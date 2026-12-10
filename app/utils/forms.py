from datetime import datetime

from app.core.timeutils import to_utc


def normalize_tags(tags: list[str] | None) -> list[str]:
    """Trim, drop blanks, and collapse case-insensitive duplicates. Keep the first spelling."""
    if not tags:
        return []
    seen: set[str] = set()
    result: list[str] = []
    for raw in tags:
        tag = raw.strip()
        if not tag:
            continue
        key = tag.casefold()
        if key in seen:
            continue
        seen.add(key)
        result.append(tag)
    return result


def parse_tags(raw_tags: str | None) -> list[str]:
    if not raw_tags:
        return []
    return normalize_tags(raw_tags.split(","))


def parse_datetime(value: str | None) -> datetime | None:
    if not value or not value.strip():
        return None
    return to_utc(datetime.fromisoformat(value.strip()))
