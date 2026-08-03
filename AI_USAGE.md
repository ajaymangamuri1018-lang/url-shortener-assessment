# AI-assisted development record

## Tool and scope

OpenAI Codex was used in this development session to read the assignment/rubric, normalize requirements, design the architecture, generate the initial implementation and tests, run deterministic validation, diagnose failures, and refine documentation.

The prompt supplied the full assessment and asked for an end-to-end working result with short explanations. The work was then decomposed into application, orchestration, tests, security, and documentation rather than asking AI for one monolithic code dump.

## Accepted, changed, and rejected outputs

| AI proposal | Decision | Validation |
| --- | --- | --- |
| Layered HTTP/service/repository application | Accepted | Unit and HTTP integration tests |
| Explicit DAG with stage contracts | Accepted | Orchestration state/failure tests and demo traces |
| SQLite for the local prototype | Accepted with documented scale limit | Concurrent transaction test |
| Hosted LLM as a runtime requirement | Rejected | Offline deterministic execution is safer and reproducible; provider boundary remains extensible |
| Framework dependencies for convenience | Rejected | Standard library covers the prototype and avoids setup/network risk |
| Silent assumptions for “more secure” | Rejected | Workflow stops at a clarification gate |

## Hallucination and quality controls

- The original PDFs were extracted and visually checked before implementation.
- Every API behavior is tied to an OpenAPI contract and executable tests.
- Generated code is compiled/imported and tested, including failures, concurrency, expiry, rate limits, retry exhaustion, rollback, safe-stop, resume, and requirement revision.
- Claims about workflow behavior are backed by `state.json`, stage artifacts, and `audit.jsonl`.
- AI output is not treated as approval: named humans own architecture and release gates.

