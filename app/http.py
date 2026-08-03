from __future__ import annotations

import hmac
import json
import logging
import threading
import time
import uuid
from collections import defaultdict, deque
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import unquote, urlsplit

from app.config import Config
from app.errors import AppError, RateLimitError, UnauthorizedError, ValidationError
from app.repository import SQLiteURLRepository
from app.service import URLShortenerService


LOGGER = logging.getLogger("url_shortener")


class RateLimiter:
    def __init__(self, limit: int, window_seconds: int):
        self.limit = limit
        self.window_seconds = window_seconds
        self._requests: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def check(self, key: str) -> None:
        now = time.monotonic()
        threshold = now - self.window_seconds
        with self._lock:
            entries = self._requests[key]
            while entries and entries[0] <= threshold:
                entries.popleft()
            if len(entries) >= self.limit:
                retry_after = max(1, int(self.window_seconds - (now - entries[0])) + 1)
                raise RateLimitError(retry_after)
            entries.append(now)


class ShortenerHTTPServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address: tuple[str, int], config: Config):
        repository = SQLiteURLRepository(config.db_path)
        repository.initialize()
        self.config = config
        self.repository = repository
        self.service = URLShortenerService(repository, config.base_url)
        self.rate_limiter = RateLimiter(
            config.rate_limit_requests, config.rate_limit_window_seconds
        )
        self.started_at = time.monotonic()
        self.metrics: dict[str, int] = defaultdict(int)
        self.metrics_lock = threading.Lock()
        super().__init__(address, ShortenerHandler)

    def count(self, metric: str) -> None:
        with self.metrics_lock:
            self.metrics[metric] += 1


class ShortenerHandler(BaseHTTPRequestHandler):
    server: ShortenerHTTPServer
    protocol_version = "HTTP/1.1"

    def log_message(self, _format: str, *args: object) -> None:
        return

    def _request_id(self) -> str:
        supplied = self.headers.get("X-Request-ID", "")
        if 1 <= len(supplied) <= 64 and supplied.replace("-", "").isalnum():
            return supplied
        return uuid.uuid4().hex

    def _send_json(
        self,
        status: int,
        payload: dict[str, Any],
        *,
        request_id: str,
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        encoded = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(encoded)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Request-ID", request_id)
        for name, value in (extra_headers or {}).items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(encoded)

    def _send_empty(self, status: int, *, request_id: str) -> None:
        self.send_response(status)
        self.send_header("Content-Length", "0")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Request-ID", request_id)
        self.end_headers()

    def _read_json(self) -> dict[str, Any]:
        content_type = self.headers.get("Content-Type", "").split(";", 1)[0].strip()
        if content_type != "application/json":
            raise ValidationError("Content-Type must be application/json")
        raw_length = self.headers.get("Content-Length")
        if raw_length is None:
            raise ValidationError("Content-Length is required")
        try:
            length = int(raw_length)
        except ValueError as exc:
            raise ValidationError("Content-Length is invalid") from exc
        if length < 1 or length > self.server.config.max_body_bytes:
            raise ValidationError("request body size is invalid")
        try:
            payload = json.loads(self.rfile.read(length))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValidationError("request body must contain valid JSON") from exc
        if not isinstance(payload, dict):
            raise ValidationError("request body must be a JSON object")
        return payload

    def _require_management_auth(self) -> None:
        expected = self.server.config.management_api_key
        if expected and not hmac.compare_digest(self.headers.get("X-API-Key", ""), expected):
            raise UnauthorizedError()

    def _rate_limit(self, category: str) -> None:
        client = self.client_address[0] if self.client_address else "unknown"
        self.server.rate_limiter.check(f"{category}:{client}")

    def _log(self, *, request_id: str, status: int, started: float) -> None:
        event = {
            "event": "http_request",
            "request_id": request_id,
            "method": self.command,
            "route": urlsplit(self.path).path,
            "status": status,
            "duration_ms": round((time.monotonic() - started) * 1000, 2),
        }
        LOGGER.info(json.dumps(event, separators=(",", ":")))

    def _handle(self) -> None:
        request_id = self._request_id()
        started = time.monotonic()
        status = HTTPStatus.INTERNAL_SERVER_ERROR
        self.server.count("requests_total")
        try:
            path = unquote(urlsplit(self.path).path)
            segments = [segment for segment in path.split("/") if segment]
            if self.command == "GET" and path == "/health":
                status = HTTPStatus.OK
                self._send_json(
                    status,
                    {"status": "ok", "database": "ready"},
                    request_id=request_id,
                )
                return
            if self.command == "GET" and path == "/metrics":
                self._require_management_auth()
                status = HTTPStatus.OK
                with self.server.metrics_lock:
                    metrics = dict(self.server.metrics)
                self._send_json(
                    status,
                    {
                        **metrics,
                        "url_count": self.server.repository.count_urls(),
                        "uptime_seconds": round(time.monotonic() - self.server.started_at, 3),
                    },
                    request_id=request_id,
                )
                return
            if self.command == "POST" and path == "/api/urls":
                self._require_management_auth()
                self._rate_limit("management")
                result, replayed = self.server.service.create(
                    self._read_json(),
                    idempotency_key=self.headers.get("Idempotency-Key"),
                )
                status = HTTPStatus.OK if replayed else HTTPStatus.CREATED
                self._send_json(status, result, request_id=request_id)
                return
            if len(segments) == 3 and segments[:2] == ["api", "urls"]:
                self._require_management_auth()
                code = segments[2]
                if self.command == "GET":
                    status = HTTPStatus.OK
                    self._send_json(
                        status,
                        self.server.service.details(code),
                        request_id=request_id,
                    )
                    return
                if self.command == "DELETE":
                    self._rate_limit("management")
                    self.server.service.disable(code)
                    status = HTTPStatus.NO_CONTENT
                    self._send_empty(status, request_id=request_id)
                    return
            if (
                self.command == "GET"
                and len(segments) == 4
                and segments[:2] == ["api", "urls"]
                and segments[3] == "analytics"
            ):
                self._require_management_auth()
                status = HTTPStatus.OK
                self._send_json(
                    status,
                    self.server.service.analytics(segments[2]),
                    request_id=request_id,
                )
                return
            if self.command == "GET" and len(segments) == 1:
                self._rate_limit("redirect")
                destination = self.server.service.resolve_and_record(segments[0])
                status = HTTPStatus.FOUND
                self.send_response(status)
                self.send_header("Location", destination)
                self.send_header("Content-Length", "0")
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Request-ID", request_id)
                self.end_headers()
                return
            raise AppError("route_not_found", "Route was not found", 404)
        except AppError as exc:
            status = exc.status
            self.server.count("errors_total")
            headers = {}
            if exc.status == HTTPStatus.TOO_MANY_REQUESTS:
                headers["Retry-After"] = str(exc.details["retry_after_seconds"])
            self._send_json(
                exc.status,
                {
                    "error": {
                        "code": exc.code,
                        "message": exc.message,
                        **({"details": exc.details} if exc.details else {}),
                    }
                },
                request_id=request_id,
                extra_headers=headers,
            )
        except Exception:
            self.server.count("errors_total")
            LOGGER.exception("unhandled request error request_id=%s", request_id)
            self._send_json(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                {"error": {"code": "internal_error", "message": "Internal server error"}},
                request_id=request_id,
            )
        finally:
            self._log(request_id=request_id, status=int(status), started=started)

    do_GET = _handle
    do_POST = _handle
    do_DELETE = _handle


def build_server(config: Config, *, port: int | None = None) -> ShortenerHTTPServer:
    return ShortenerHTTPServer((config.host, config.port if port is None else port), config)

