from __future__ import annotations

import json
import sys
from pathlib import Path

WORKSPACE = Path(__file__).resolve().parents[1]
if str(WORKSPACE) not in sys.path:
    sys.path.insert(0, str(WORKSPACE))

from agentic.graph import Orchestrator


TERMINAL = {"SUCCEEDED", "FAILED", "ROLLED_BACK", "SAFE_STOPPED"}


def run_scenario(orchestrator: Orchestrator, name: str) -> dict[str, object]:
    state = orchestrator.create(name)
    checkpoints: list[str] = []
    while state.status not in TERMINAL:
        state = orchestrator.run(state)
        if state.status in {"WAITING_FOR_APPROVAL", "NEEDS_CLARIFICATION"}:
            assert state.pending_approval is not None
            gate = state.pending_approval["gate"]
            checkpoints.append(gate)
            evidence = state.pending_approval.get("evidence_artifact") or "questions reviewed"
            print(f"[{name}] HUMAN CHECKPOINT: {gate} evidence={evidence}")
            state = orchestrator.approve(
                state,
                gate,
                actor="demo-human-reviewer",
                reason=f"Demo reviewer inspected {gate} evidence and accepted the documented scope",
            )
    result = {
        "workflow_id": state.workflow_id,
        "scenario": name,
        "status": state.status,
        "human_checkpoints": checkpoints,
        "retry_count": state.metrics["retry_count"],
        "replanning_count": state.metrics["replanning_count"],
        "rollback_count": state.metrics["rollback_count"],
        "trace": f"artifacts/{state.workflow_id}/audit.jsonl",
        "summary": f"artifacts/{state.workflow_id}/final-summary.json",
    }
    print(json.dumps(result, indent=2, sort_keys=True))
    return result


def main() -> None:
    orchestrator = Orchestrator(
        workspace=WORKSPACE,
        artifact_root=WORKSPACE / "artifacts",
    )
    results = [run_scenario(orchestrator, name) for name in ("greenfield", "brownfield", "ambiguous")]
    print("\nALL SCENARIOS")
    print(json.dumps(results, indent=2, sort_keys=True))
    print("\nRELIABILITY METRICS")
    print(json.dumps(orchestrator.store.aggregate_metrics(), indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
