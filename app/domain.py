from __future__ import annotations

import hashlib
import ipaddress
import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from urllib.parse import urlsplit

from app.errors import ValidationError


ALIAS_PATTERN = re.compile(r"^[A-Za-z0-9_-]{4,32}$")
RESERVED_ALIASES = {"api", "health", "metrics", "admin", "docs", "openapi"}


def utc_now() -> datetime:
    return datetime.now(UTC)


def to_iso(value: datetime) -> str:
    return value.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def parse_iso_datetime(raw: object, *, must_be_future: bool = False) -> datetime | None:
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise ValidationError("expires_at must be an ISO-8601 string or null")
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValidationError("expires_at must be a valid ISO-8601 timestamp") from exc
    if parsed.tzinfo is None:
        raise ValidationError("expires_at must include a timezone")
    parsed = parsed.astimezone(UTC)
    if must_be_future and parsed <= utc_now():
        raise ValidationError("expires_at must be in the future")
    return parsed


def validate_destination(raw: object) -> str:
    if not isinstance(raw, str) or not raw.strip():
        raise ValidationError("url is required and must be a string")
    value = raw.strip()
    if len(value) > 2_048:
        raise ValidationError("url must not exceed 2048 characters")
    if any(ord(character) < 32 for character in value):
        raise ValidationError("url must not contain control characters")

    try:
        parsed = urlsplit(value)
        _ = parsed.port
    except ValueError as exc:
        raise ValidationError("url is malformed") from exc
    if parsed.scheme.lower() not in {"http", "https"}:
        raise ValidationError("only http and https destinations are allowed")
    if not parsed.hostname:
        raise ValidationError("url must contain a hostname")
    if parsed.username or parsed.password:
        raise ValidationError("url credentials are not allowed")

    hostname = parsed.hostname.rstrip(".").lower()
    if hostname == "localhost" or hostname.endswith(".localhost") or hostname.endswith(".local"):
        raise ValidationError("local destinations are not allowed")
    if "." not in hostname:
        raise ValidationError("single-label hostnames are not allowed")
    try:
        address = ipaddress.ip_address(hostname)
    except ValueError:
        address = None
    if address and (
        address.is_private
        or address.is_loopback
        or address.is_link_local
        or address.is_multicast
        or address.is_reserved
        or address.is_unspecified
    ):
        raise ValidationError("private or non-routable destinations are not allowed")
    return value


def validate_alias(raw: object) -> str | None:
    if raw is None:
        return None
    if not isinstance(raw, str) or not ALIAS_PATTERN.fullmatch(raw):
        raise ValidationError(
            "custom_alias must be 4-32 characters using letters, numbers, '_' or '-'"
        )
    if raw.lower() in RESERVED_ALIASES:
        raise ValidationError("custom_alias uses a reserved route")
    return raw


def request_fingerprint(url: str, alias: str | None, expires_at: datetime | None) -> str:
    payload = {
        "url": url,
        "custom_alias": alias,
        "expires_at": to_iso(expires_at) if expires_at else None,
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


@dataclass(frozen=True, slots=True)
class URLRecord:
    short_code: str
    original_url: str
    created_at: datetime
    expires_at: datetime | None
    is_active: bool
    click_count: int = 0

    @property
    def is_expired(self) -> bool:
        return self.expires_at is not None and self.expires_at <= utc_now()

    def to_dict(self, base_url: str) -> dict[str, object]:
        return {
            "short_code": self.short_code,
            "short_url": f"{base_url.rstrip('/')}/{self.short_code}",
            "original_url": self.original_url,
            "created_at": to_iso(self.created_at),
            "expires_at": to_iso(self.expires_at) if self.expires_at else None,
            "is_active": self.is_active and not self.is_expired,
            "click_count": self.click_count,
        }

