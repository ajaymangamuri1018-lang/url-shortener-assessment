from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from typing import Any


def now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


@dataclass(slots=True)
class StageRecord:
    status: str = "PENDING"
    attempts: int = 0
    started_at: str | None = None
    ended_at: str | None = None
    duration_ms: float = 0.0
    input_fingerprint: str | None = None
    output_artifact_id: str | None = None
    output_path: str | None = None
    error: str | None = None
    fallback_used: bool = False

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> "StageRecord":
        return cls(**value)


@dataclass(slots=True)
class WorkflowState:
    workflow_id: str
    scenario: str
    request: str
    workspace: str
    scenario_config: dict[str, Any]
    status: str = "CREATED"
    current_stage: str | None = None
    requirement_version: int = 1
    created_at: str = field(default_factory=now_iso)
    updated_at: str = field(default_factory=now_iso)
    completed_at: str | None = None
    normalized_requirement: dict[str, Any] = field(default_factory=dict)
    assumptions: list[str] = field(default_factory=list)
    open_questions: list[str] = field(default_factory=list)
    acceptance_criteria: list[str] = field(default_factory=list)
    selected_files: list[dict[str, Any]] = field(default_factory=list)
    decisions: list[dict[str, Any]] = field(default_factory=list)
    task_graph: list[dict[str, Any]] = field(default_factory=list)
    generated_artifacts: list[dict[str, Any]] = field(default_factory=list)
    validation_results: list[dict[str, Any]] = field(default_factory=list)
    approvals: list[dict[str, Any]] = field(default_factory=list)
    risks: list[dict[str, Any]] = field(default_factory=list)
    requirement_history: list[dict[str, Any]] = field(default_factory=list)
    stale_artifact_ids: list[str] = field(default_factory=list)
    rollback_paths: list[str] = field(default_factory=list)
    pending_approval: dict[str, Any] | None = None
    stage_records: dict[str, StageRecord] = field(default_factory=dict)
    stage_outputs: dict[str, dict[str, Any]] = field(default_factory=dict)
    metrics: dict[str, Any] = field(
        default_factory=lambda: {
            "retry_count": 0,
            "rollback_count": 0,
            "replanning_count": 0,
            "tool_call_count": 0,
            "model_call_count": 0,
            "recovery_durations_ms": [],
        }
    )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> "WorkflowState":
        raw_records = value.pop("stage_records", {})
        state = cls(**value)
        state.stage_records = {
            name: StageRecord.from_dict(record) for name, record in raw_records.items()
        }
        return state

    def latest_approval(self, gate: str) -> dict[str, Any] | None:
        for approval in reversed(self.approvals):
            if (
                approval["gate"] == gate
                and approval.get("requirement_version", 1) == self.requirement_version
            ):
                return approval
        return None

    def apply_stage_output(self, stage: str, output: dict[str, Any]) -> None:
        self.stage_outputs[stage] = output
        replace_fields = (
            "normalized_requirement",
            "assumptions",
            "open_questions",
            "acceptance_criteria",
            "selected_files",
            "task_graph",
        )
        for name in replace_fields:
            if name in output:
                setattr(self, name, output[name])
        for name in ("decisions", "generated_artifacts", "validation_results", "risks"):
            for item in output.get(name, []):
                collection = getattr(self, name)
                if item not in collection:
                    collection.append(item)
