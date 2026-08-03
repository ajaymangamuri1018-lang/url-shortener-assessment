from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(slots=True)
class AppError(Exception):
    code: str
    message: str
    status: int
    details: dict[str, Any] = field(default_factory=dict)

    def __str__(self) -> str:
        return self.message


class ValidationError(AppError):
    def __init__(self, message: str, *, details: dict[str, Any] | None = None):
        super().__init__("validation_error", message, 400, details or {})


class NotFoundError(AppError):
    def __init__(self, message: str = "Short link was not found"):
        super().__init__("not_found", message, 404)


class GoneError(AppError):
    def __init__(self, message: str = "Short link is no longer active"):
        super().__init__("gone", message, 410)


class ConflictError(AppError):
    def __init__(self, message: str, *, code: str = "conflict"):
        super().__init__(code, message, 409)


class UnauthorizedError(AppError):
    def __init__(self):
        super().__init__("unauthorized", "A valid management API key is required", 401)


class RateLimitError(AppError):
    def __init__(self, retry_after: int):
        super().__init__(
            "rate_limited",
            "Too many requests; retry later",
            429,
            {"retry_after_seconds": retry_after},
        )

