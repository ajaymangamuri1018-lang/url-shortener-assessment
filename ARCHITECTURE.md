# Architecture

## System in one view

```text
Client -> HTTP handler -> URL service -> SQLite repository
                  |             |
                  |             +-> URLs + atomic click events
                  +-> validation, auth, rate limit, JSON logs

Requirement -> Governed DAG -> stage artifacts -> validation -> final report
                    |                  |
                    +-> state/audit    +-> human approval gates
```

The application uses transport, service, and repository boundaries. SQLite is local persistence; the repository can later be replaced by PostgreSQL without changing the HTTP contract.

## Agentic dependency graph

```mermaid
flowchart TD
  I[Intake] --> R[Requirement analysis]
  R --> E[Repository exploration]
  R --> C{Clarification gate}
  E --> P[Dependency planning]
  C --> P
  P --> A[Architecture review]
  A --> HA{Human architecture approval}
  HA --> IM[Implementation proposal]
  HA --> TP[Test planning]
  IM --> D[Documentation]
  IM --> TE[Test execution]
  TP --> TE
  IM --> S[Security review]
  IM --> CR[Code review]
  TE --> CR
  D --> V[Validation sync]
  TE --> V
  S --> V
  CR --> V
  V --> HR{Human release approval}
  HR --> RR[Release readiness]
  RR --> F[Final summary]
  CR -. reviewer replan .-> IM
  V -. failure/rollback .-> IM
```

The executor runs every ready node in a parallel wave and synchronizes on dependencies. Stages have required output keys as exit gates. Missing output fails the stage.

## Responsibilities

| Stage | Responsibility |
| --- | --- |
| Requirement analyst | Intent, ambiguity, assumptions, acceptance criteria |
| Repository explorer | Bounded search, impacted files, evidence, data flow |
| Planner/architect | Dependency graph, design, alternatives, risks |
| Implementer/tester | Sandboxed change manifest, tests, deterministic tools |
| Security/code reviewer | Guardrails, maintainability, regression checks |
| Release reviewer | Validation sync, rollback plan, readiness |
| Human owner | Clarification, architecture approval, final release decision |

## State and context

`state.json` stores requirement versions, assumptions, decisions, selected files, task graph, stage status, artifact hashes, approvals, risks, metrics, and stale outputs. Writes are atomic, so a stopped process can resume.

Each stage receives only a relevant context slice. Context is capped at 12,000 characters; larger details remain in content-addressed artifacts. Audit logs redact likely credentials.

When a requirement changes, the old requirement is retained in history, dependent artifacts are marked stale, and the graph re-enters at intake. Brownfield code review demonstrates a non-linear replan to implementation.

## Governance and recovery

- Automatic: repository reads, bounded search, plans, sandbox artifacts, tests, static checks, documentation drafts.
- Human-owned: ambiguity decisions, architecture, production changes, migrations, deployment, destructive work, and release.
- Retry: transient stages retry at most twice.
- Fallback: architecture may use a deterministic template after retry exhaustion; fallback cannot approve code or release.
- Rollback: failed downstream validation moves the proposed implementation artifact into a recoverable rollback area; the real workspace is never mutated by a scenario run.
- Safe stop: rejected approval or forbidden command ends the workflow without retry.

## Important decisions

1. Standard-library Python + SQLite: simplest reproducible local run. Tradeoff: not multi-node infrastructure.
2. Deterministic stage agents: reproducible tests and no secret/code exfiltration. Tradeoff: less open-ended generation than a hosted model.
3. Explicit internal DAG: shows governance mechanics without hiding them behind a framework. A provider or new stage can be added through the stage function/definition contracts.
4. Soft deletion and retained analytics: safer recovery and audit behavior than hard deletion.

See `docs/decisions/001-technology-and-orchestration.md` for alternatives.

## Production evolution

Use a managed relational database, Redis-backed distributed rate limiting, queue-based analytics, DNS/egress enforcement, centralized telemetry, secrets management, SSO/RBAC, dependency/SAST scanning, and a deployment controller. These changes preserve the current component boundaries and human release gate.

