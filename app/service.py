from __future__ import annotations

import secrets
import string
from typing import Any

from app.domain import (
    URLRecord,
    parse_iso_datetime,
    request_fingerprint,
    utc_now,
    validate_alias,
    validate_destination,
)
from app.errors import ConflictError, GoneError, ValidationError
from app.repository import SQLiteURLRepository


CODE_ALPHABET = string.ascii_letters + string.digits


class URLShortenerService:
    def __init__(self, repository: SQLiteURLRepository, base_url: str):
        self.repository = repository
        self.base_url = base_url.rstrip("/")

    @staticmethod
    def _new_code(length: int = 8) -> str:
        return "".join(secrets.choice(CODE_ALPHABET) for _ in range(length))

    def create(
        self, payload: dict[str, Any], *, idempotency_key: str | None = None
    ) -> tuple[dict[str, object], bool]:
        if not isinstance(payload, dict):
            raise ValidationError("request body must be a JSON object")
        unknown = set(payload) - {"url", "custom_alias", "expires_at"}
        if unknown:
            raise ValidationError(
                "request contains unsupported fields",
                details={"fields": sorted(unknown)},
            )
        if idempotency_key is not None:
            if not 1 <= len(idempotency_key) <= 128:
                raise ValidationError("Idempotency-Key must be 1-128 characters")
            if any(ord(character) < 33 or ord(character) > 126 for character in idempotency_key):
                raise ValidationError("Idempotency-Key contains invalid characters")

        destination = validate_destination(payload.get("url"))
        custom_alias = validate_alias(payload.get("custom_alias"))
        expires_at = parse_iso_datetime(payload.get("expires_at"), must_be_future=True)
        fingerprint = request_fingerprint(destination, custom_alias, expires_at)

        attempts = 1 if custom_alias else 5
        for attempt in range(attempts):
            code = custom_alias or self._new_code()
            record = URLRecord(
                short_code=code,
                original_url=destination,
                created_at=utc_now(),
                expires_at=expires_at,
                is_active=True,
            )
            try:
                saved, replayed = self.repository.create(
                    record,
                    idempotency_key=idempotency_key,
                    request_hash=fingerprint,
                )
                return saved.to_dict(self.base_url), replayed
            except ConflictError:
                if custom_alias or attempt == attempts - 1:
                    raise
        raise RuntimeError("short-code generation exhausted")

    def details(self, short_code: str) -> dict[str, object]:
        record = self.repository.get(short_code)
        return record.to_dict(self.base_url)

    def resolve_and_record(self, short_code: str) -> str:
        record = self.repository.get(short_code)
        if not record.is_active or record.is_expired:
            raise GoneError()
        updated = self.repository.record_click(short_code, utc_now())
        return updated.original_url

    def analytics(self, short_code: str) -> dict[str, object]:
        record, recent_clicks = self.repository.analytics(short_code)
        return {
            "short_code": record.short_code,
            "click_count": record.click_count,
            "recent_clicks": recent_clicks,
            "created_at": record.to_dict(self.base_url)["created_at"],
            "expires_at": record.to_dict(self.base_url)["expires_at"],
            "is_active": record.is_active and not record.is_expired,
        }

    def disable(self, short_code: str) -> None:
        self.repository.disable(short_code)

