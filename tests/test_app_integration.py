from __future__ import annotations

import http.client
import json
import tempfile
import threading
import unittest
from datetime import timedelta
from pathlib import Path

from app.config import Config
from app.domain import URLRecord, utc_now
from app.http import RateLimiter, build_server


class HTTPIntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        config = Config(
            host="127.0.0.1",
            port=0,
            base_url="http://short.test",
            db_path=Path(self.temporary.name) / "integration.db",
            rate_limit_requests=100,
            rate_limit_window_seconds=60,
        )
        self.server = build_server(config, port=0)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self.temporary.cleanup()

    def request(
        self,
        method: str,
        path: str,
        payload: dict[str, object] | None = None,
        headers: dict[str, str] | None = None,
    ) -> tuple[int, dict[str, str], object | None]:
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=3)
        body = json.dumps(payload) if payload is not None else None
        selected_headers = dict(headers or {})
        if payload is not None:
            selected_headers["Content-Type"] = "application/json"
        connection.request(method, path, body=body, headers=selected_headers)
        response = connection.getresponse()
        raw = response.read()
        response_headers = {name: value for name, value in response.getheaders()}
        connection.close()
        decoded = json.loads(raw) if raw else None
        return response.status, response_headers, decoded

    def test_complete_create_redirect_analytics_delete_flow(self) -> None:
        status, _, created = self.request(
            "POST",
            "/api/urls",
            {"url": "https://example.com/docs", "custom_alias": "docs_123"},
            {"Idempotency-Key": "demo-create-1"},
        )
        self.assertEqual(status, 201)
        assert isinstance(created, dict)
        self.assertEqual(created["short_url"], "http://short.test/docs_123")

        status, _, replayed = self.request(
            "POST",
            "/api/urls",
            {"url": "https://example.com/docs", "custom_alias": "docs_123"},
            {"Idempotency-Key": "demo-create-1"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(replayed, created)

        status, headers, body = self.request("GET", "/docs_123")
        self.assertEqual(status, 302)
        self.assertEqual(headers["Location"], "https://example.com/docs")
        self.assertIsNone(body)

        status, _, analytics = self.request("GET", "/api/urls/docs_123/analytics")
        self.assertEqual(status, 200)
        assert isinstance(analytics, dict)
        self.assertEqual(analytics["click_count"], 1)
        self.assertEqual(len(analytics["recent_clicks"]), 1)

        status, _, _ = self.request("DELETE", "/api/urls/docs_123")
        self.assertEqual(status, 204)
        status, _, error = self.request("GET", "/docs_123")
        self.assertEqual(status, 410)
        assert isinstance(error, dict)
        self.assertEqual(error["error"]["code"], "gone")

    def test_invalid_url_and_duplicate_alias_errors(self) -> None:
        status, _, error = self.request("POST", "/api/urls", {"url": "http://127.0.0.1/admin"})
        self.assertEqual(status, 400)
        self.assertEqual(error["error"]["code"], "validation_error")
        payload = {"url": "https://example.com/a", "custom_alias": "samealias"}
        self.assertEqual(self.request("POST", "/api/urls", payload)[0], 201)
        status, _, error = self.request(
            "POST",
            "/api/urls",
            {"url": "https://example.com/b", "custom_alias": "samealias"},
        )
        self.assertEqual(status, 409)
        self.assertEqual(error["error"]["code"], "alias_conflict")

    def test_expired_redirect_returns_410_without_click(self) -> None:
        record = URLRecord(
            short_code="old_link",
            original_url="https://example.com/old",
            created_at=utc_now() - timedelta(days=2),
            expires_at=utc_now() - timedelta(days=1),
            is_active=True,
        )
        self.server.repository.create(record, idempotency_key=None, request_hash="test")
        self.assertEqual(self.request("GET", "/old_link")[0], 410)
        status, _, analytics = self.request("GET", "/api/urls/old_link/analytics")
        self.assertEqual(status, 200)
        self.assertEqual(analytics["click_count"], 0)

    def test_rate_limit_and_error_contract(self) -> None:
        self.server.rate_limiter = RateLimiter(2, 60)
        for suffix in ("one", "two"):
            self.assertEqual(
                self.request("POST", "/api/urls", {"url": f"https://example.com/{suffix}"})[0],
                201,
            )
        status, headers, error = self.request(
            "POST", "/api/urls", {"url": "https://example.com/three"}
        )
        self.assertEqual(status, 429)
        self.assertIn("Retry-After", headers)
        self.assertEqual(error["error"]["code"], "rate_limited")

    def test_management_authentication_and_health(self) -> None:
        self.server.config = Config(
            host="127.0.0.1",
            port=0,
            base_url="http://short.test",
            db_path=Path(self.temporary.name) / "integration.db",
            management_api_key="0123456789abcdef",
        )
        self.assertEqual(self.request("GET", "/health")[0], 200)
        self.assertEqual(self.request("GET", "/metrics")[0], 401)
        self.assertEqual(
            self.request("GET", "/metrics", headers={"X-API-Key": "0123456789abcdef"})[0],
            200,
        )


if __name__ == "__main__":
    unittest.main()

