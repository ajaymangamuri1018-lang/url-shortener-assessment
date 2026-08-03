from __future__ import annotations

from copy import deepcopy
from typing import Any


SCENARIOS: dict[str, dict[str, Any]] = {
    "greenfield": {
        "name": "greenfield",
        "request": "Build a URL shortener with create, redirect, analytics, and reliability APIs.",
        "classification": "well_defined_greenfield",
        "functional_requirements": [
            "Create a short URL",
            "Redirect a short code to its destination",
            "Return link details and click analytics",
            "Soft-disable a short link",
        ],
        "non_functional_requirements": [
            "Persist data safely",
            "Validate untrusted URLs",
            "Provide idempotency, rate limiting, tests, and observability",
        ],
        "assumptions": [
            "The prototype is single-tenant",
            "Management authentication is optional locally and mandatory in production",
            "SQLite is sufficient locally; repository boundaries permit a managed database later",
        ],
        "acceptance_criteria": [
            "Create returns 201 and a reusable short code",
            "Redirect returns 302 and records one click atomically",
            "Analytics reports total and recent clicks",
            "Invalid or private destinations are rejected",
            "Automated unit and HTTP integration tests pass",
        ],
        "search_terms": ["URLShortenerService", "record_click", "openapi"],
        "simulate": {},
    },
    "brownfield": {
        "name": "brownfield",
        "request": "Add optional expiration support to existing short links.",
        "classification": "brownfield_enhancement",
        "functional_requirements": [
            "Accept an optional timezone-aware expires_at value",
            "Return 410 after a link expires",
            "Expose expiration in details and analytics",
        ],
        "non_functional_requirements": [
            "Preserve existing links without expiration",
            "Keep redirect and click recording race-safe",
            "Document schema, API, and rollback impact",
        ],
        "assumptions": [
            "Expiration is optional and stored in UTC",
            "Expired links retain analytics but cannot redirect",
            "Reactivation is out of scope",
        ],
        "acceptance_criteria": [
            "Future expiration values are accepted",
            "Past or timezone-less values are rejected",
            "Expired redirects return 410 without incrementing analytics",
            "Non-expiring links continue to work",
        ],
        "search_terms": ["expires_at", "is_expired", "record_click", "GoneError"],
        "simulate": {
            "transient_failures": {"repository_exploration": 1},
            "review_replan_once": True,
        },
    },
    "ambiguous": {
        "name": "ambiguous",
        "request": "Make short links more secure.",
        "classification": "ambiguous_security_change",
        "functional_requirements": [],
        "non_functional_requirements": ["Improve security without breaking public redirects"],
        "assumptions": [],
        "open_questions": [
            "Does secure mean management authentication, malicious-URL blocking, signed links, or all three?",
            "Must existing public links remain anonymously accessible?",
            "Which abuse and rate-limit thresholds are acceptable?",
        ],
        "default_assumptions": [
            "Keep public redirects anonymous",
            "Require an API key for management APIs in production",
            "Reject local/private destinations and apply per-client rate limiting",
        ],
        "acceptance_criteria": [
            "No implementation runs before ambiguity is resolved or explicitly approved",
            "Management APIs support authentication without exposing secrets in traces",
            "Private, local, credential-bearing, and malformed destinations are rejected",
            "Rate-limit failures return 429 with Retry-After",
        ],
        "search_terms": ["management_api_key", "validate_destination", "RateLimiter"],
        "simulate": {},
    },
}


def get_scenario(name: str) -> dict[str, Any]:
    try:
        return deepcopy(SCENARIOS[name])
    except KeyError as exc:
        raise ValueError(f"unknown scenario: {name}") from exc


def scenario_names() -> list[str]:
    return sorted(SCENARIOS)
