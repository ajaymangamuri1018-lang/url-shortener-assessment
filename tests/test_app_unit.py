from __future__ import annotations

import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path

from app.domain import URLRecord, utc_now, validate_alias, validate_destination
from app.errors import ConflictError, GoneError, ValidationError
from app.repository import SQLiteURLRepository
from app.service import URLShortenerService


class DomainValidationTests(unittest.TestCase):
    def test_accepts_public_http_and_https_urls(self) -> None:
        self.assertEqual(validate_destination("https://example.com/a?q=1"), "https://example.com/a?q=1")
        self.assertEqual(validate_destination("http://docs.python.org/3/"), "http://docs.python.org/3/")

    def test_rejects_unsafe_destinations(self) -> None:
        for value in (
            "ftp://example.com/file",
            "http://localhost/admin",
            "http://127.0.0.1/private",
            "http://10.0.0.1/private",
            "http://user:password@example.com",
            "https://intranet/path",
            "https://example.com\r\nX-Bad: yes",
        ):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                validate_destination(value)

    def test_alias_validation(self) -> None:
        self.assertEqual(validate_alias("valid_alias"), "valid_alias")
        for alias in ("abc", "contains space", "api", "x" * 33):
            with self.subTest(alias=alias), self.assertRaises(ValidationError):
                validate_alias(alias)


class ServiceAndRepositoryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.repository = SQLiteURLRepository(Path(self.temporary.name) / "test.db")
        self.repository.initialize()
        self.service = URLShortenerService(self.repository, "http://sho.rt")

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def test_create_details_and_disable(self) -> None:
        created, replayed = self.service.create(
            {"url": "https://example.com/article", "custom_alias": "article_1"}
        )
        self.assertFalse(replayed)
        self.assertEqual(created["short_url"], "http://sho.rt/article_1")
        self.assertEqual(self.service.details("article_1")["click_count"], 0)
        self.service.disable("article_1")
        with self.assertRaises(GoneError):
            self.service.resolve_and_record("article_1")

    def test_idempotency_replays_same_request_and_rejects_different_request(self) -> None:
        payload = {"url": "https://example.com/a", "custom_alias": "same_key"}
        first, replayed = self.service.create(payload, idempotency_key="request-123")
        self.assertFalse(replayed)
        second, replayed = self.service.create(payload, idempotency_key="request-123")
        self.assertTrue(replayed)
        self.assertEqual(first["short_code"], second["short_code"])
        with self.assertRaises(ConflictError):
            self.service.create(
                {"url": "https://example.com/b", "custom_alias": "other_key"},
                idempotency_key="request-123",
            )

    def test_duplicate_alias_conflicts(self) -> None:
        self.service.create({"url": "https://example.com/a", "custom_alias": "duplicate"})
        with self.assertRaises(ConflictError):
            self.service.create({"url": "https://example.com/b", "custom_alias": "duplicate"})

    def test_expired_link_is_gone_and_does_not_record_click(self) -> None:
        record = URLRecord(
            short_code="expired1",
            original_url="https://example.com/old",
            created_at=utc_now() - timedelta(days=2),
            expires_at=utc_now() - timedelta(days=1),
            is_active=True,
        )
        self.repository.create(record, idempotency_key=None, request_hash="test")
        with self.assertRaises(GoneError):
            self.service.resolve_and_record("expired1")
        self.assertEqual(self.service.analytics("expired1")["click_count"], 0)

    def test_click_count_is_atomic_under_concurrency(self) -> None:
        created, _ = self.service.create(
            {"url": "https://example.com/concurrent", "custom_alias": "concurrent"}
        )
        code = str(created["short_code"])
        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(lambda _: self.repository.record_click(code, utc_now()), range(24)))
        analytics = self.service.analytics(code)
        self.assertEqual(analytics["click_count"], 24)
        self.assertEqual(len(analytics["recent_clicks"]), 10)

    def test_create_rejects_unknown_fields_and_bad_expiration(self) -> None:
        with self.assertRaises(ValidationError):
            self.service.create({"url": "https://example.com", "surprise": True})
        with self.assertRaises(ValidationError):
            self.service.create(
                {"url": "https://example.com", "expires_at": "2026-01-01T00:00:00"}
            )


if __name__ == "__main__":
    unittest.main()

