# Agentic URL Shortener Assessment

This repository contains two working parts:

1. A URL shortener API with redirects, analytics, expiration, idempotency, rate limiting, soft deletion, authentication boundaries, and SQLite persistence.
2. A governed SDLC workflow that converts a requirement into plans, review gates, validation evidence, audit traces, and a final engineering report.

It uses only Python's standard library. No package installation, API key, cloud account, or network call is required.

## Quick start

Prerequisite: Python 3.11 or newer.

```bash
cd /Users/manan.sodhi/Desktop/assessment
python3 -m unittest discover -s tests -v
python3 scripts/demo.py
python3 -m app.main
```

Expected:

- Tests end with `OK`.
- The demo ends with three `SUCCEEDED` workflows.
- The API prints `server_started` and listens on `http://127.0.0.1:8080`.

The same shortcuts are available as `make test`, `make demo`, and `make run`.

## Verify the URL shortener

Keep the server running in terminal 1. In terminal 2:

```bash
curl -i -X POST http://127.0.0.1:8080/api/urls \
  -H 'Content-Type: application/json' \
  -H 'Idempotency-Key: local-demo-1' \
  -d '{"url":"https://example.com/docs","custom_alias":"my_docs"}'
```

Expected: `HTTP/1.1 201 Created` and JSON containing `"short_code":"my_docs"`.

```bash
curl -i http://127.0.0.1:8080/my_docs
```

Expected: `HTTP/1.1 302 Found` and `Location: https://example.com/docs`.

```bash
curl -s http://127.0.0.1:8080/api/urls/my_docs/analytics
```

Expected: JSON containing `"click_count":1` and one recent click.

```bash
curl -i -X DELETE http://127.0.0.1:8080/api/urls/my_docs
curl -i http://127.0.0.1:8080/my_docs
```

Expected: delete returns `204`; the later redirect returns `410 Gone`.

## Verify the agentic workflow

The easiest full demonstration is:

```bash
python3 scripts/demo.py
```

Input examples:

| Scenario | Input | Expected outcome |
| --- | --- | --- |
| Greenfield | Build create, redirect, and analytics APIs | Plan, two human gates, tests, final report |
| Brownfield | Add optional link expiration | Impacted files, one bounded retry, reviewer replan, regression validation |
| Ambiguous | Make short links more secure | Stop for clarification before planning or code |

`scripts/demo.py` clearly labels simulated local human checkpoints. Real CLI usage pauses and requires an explicit person:

```bash
python3 -m agentic.cli run --scenario ambiguous
python3 -m agentic.cli approve WORKFLOW_ID clarification \
  --actor your-name --reason 'Keep redirects public; approve the listed controls' --resume
python3 -m agentic.cli approve WORKFLOW_ID architecture \
  --actor your-name --reason 'Architecture and tradeoffs reviewed' --resume
python3 -m agentic.cli approve WORKFLOW_ID release \
  --actor your-name --reason 'Validation evidence reviewed' --resume
```

Replace `WORKFLOW_ID` with the ID printed by the previous command. Inspect evidence with:

```bash
python3 -m agentic.cli show WORKFLOW_ID
python3 -m agentic.cli metrics
```

Each run stores:

- `artifacts/WORKFLOW_ID/state.json`: resumable structured state.
- `artifacts/WORKFLOW_ID/audit.jsonl`: stage, tool, retry, approval, and decision trace.
- `artifacts/WORKFLOW_ID/stages/`: content-addressed stage outputs.
- `artifacts/WORKFLOW_ID/final-summary.json`: reviewable final outcome.

## Configuration

Copy values from `.env.example` into your shell if needed. Important settings:

| Variable | Default | Meaning |
| --- | --- | --- |
| `APP_PORT` | `8080` | Local HTTP port |
| `DATABASE_PATH` | `data/url_shortener.db` | SQLite file |
| `BASE_URL` | `http://127.0.0.1:8080` | Returned short-link base |
| `MANAGEMENT_API_KEY` | empty locally | `X-API-Key` for management APIs |
| `RATE_LIMIT_REQUESTS` | `60` | Requests per client/window |

`APP_ENV=production` refuses to start unless `MANAGEMENT_API_KEY` has at least 16 characters.

## Other commands

```bash
make test          # all application and orchestration tests
make test-app      # only URL shortener tests
make demo          # all three scenarios
make reset         # removes only local artifacts and the local SQLite database
podman compose up --build
```

If port 8080 is busy, run `APP_PORT=8090 BASE_URL=http://127.0.0.1:8090 python3 -m app.main`.

## Documentation map

- [ARCHITECTURE.md](ARCHITECTURE.md): components, graph, gates, state, and tradeoffs.
- [SECURITY.md](SECURITY.md): guardrails and production risks.
- [AI_USAGE.md](AI_USAGE.md): how Codex was used and how outputs were checked.
- [LIMITATIONS.md](LIMITATIONS.md): honest prototype boundaries.
- [FINAL_SUMMARY.md](FINAL_SUMMARY.md): short assessment outcome.
- [openapi.yaml](openapi.yaml): API contract.
- [docs/workflow-state.schema.json](docs/workflow-state.schema.json): durable state contract.
- [reports/validation.md](reports/validation.md): actual test and demo evidence.
- `docs/scenarios/`: the three required scenario narratives.
