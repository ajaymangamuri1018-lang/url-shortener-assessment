# Validation evidence

Validated on 2026-08-03 with Python 3.14.6 on macOS.

## Automated suite

Command: `python3 -m unittest discover -s tests -v`

Actual result: 25 tests ran; `OK`.

Covered: URL validation, alias conflicts, idempotency, expiration, soft deletion, 24 concurrent clicks, real HTTP create/redirect/analytics/delete, authentication, rate limiting, all three workflows, retry/fallback/replan, approval rejection, rollback, policy safe-stop, resume, requirement revision, missing repository, and tool timeout.

## Three-scenario demo

Command: `python3 scripts/demo.py`

Actual result:

- Greenfield: `SUCCEEDED`; architecture + release approvals; 0 retries; 0 rollbacks.
- Brownfield: `SUCCEEDED`; architecture + release approvals; 1 retry; 1 dynamic replan; 0 rollbacks.
- Ambiguous: `SUCCEEDED`; clarification + architecture + release approvals; 0 retries; 0 rollbacks.
- Aggregate success rate: `1.0` for the three demo workflows.

## Manual API check

Actual sequence: create `201`, redirect `302`, analytics `200` with `click_count: 1`, disable `204`, later redirect `410`.
