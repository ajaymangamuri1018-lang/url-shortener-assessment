# ADR 001: Technology and orchestration

Status: Accepted for prototype.

Decision: use Python standard library, SQLite, an explicit DAG executor, JSON state/artifacts, and JSONL audit traces.

Why: reviewers can run all behavior without credentials or dependency downloads. Transactions, HTTP, concurrency, persistence, and testing remain real rather than mocked.

Alternatives:

- FastAPI/PostgreSQL: stronger production baseline, but adds installation and infrastructure cost for a 2-3 day portable prototype.
- LangGraph/hosted LLM: more generative, but obscures some control mechanics and requires network credentials.
- One sequential script: simpler, but fails the required parallel, stateful, governed, non-linear execution model.

Consequences: the prototype is easy to audit and extend, while production needs distributed infrastructure and a governed model adapter.

