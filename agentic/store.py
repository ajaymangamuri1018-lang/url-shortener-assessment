from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
from pathlib import Path
from typing import Any

from agentic.models import WorkflowState, now_iso
from agentic.policies import redact


class ArtifactStore:
    def __init__(self, root: Path | str):
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def workflow_dir(self, workflow_id: str) -> Path:
        if not workflow_id.replace("-", "").isalnum():
            raise ValueError("invalid workflow id")
        path = (self.root / workflow_id).resolve()
        if self.root not in path.parents:
            raise ValueError("workflow path escapes artifact root")
        return path

    def create(self, state: WorkflowState) -> None:
        directory = self.workflow_dir(state.workflow_id)
        (directory / "stages").mkdir(parents=True, exist_ok=False)
        (directory / "rollback").mkdir()
        self.save(state)
        self.audit(
            state.workflow_id,
            {"event": "workflow_created", "scenario": state.scenario, "status": state.status},
        )

    def save(self, state: WorkflowState) -> None:
        state.updated_at = now_iso()
        directory = self.workflow_dir(state.workflow_id)
        directory.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(redact(state.to_dict()), indent=2, sort_keys=True) + "\n"
        with tempfile.NamedTemporaryFile(
            "w", encoding="utf-8", dir=directory, delete=False
        ) as temporary:
            temporary.write(payload)
            temporary_path = Path(temporary.name)
        os.replace(temporary_path, directory / "state.json")

    def load(self, workflow_id: str) -> WorkflowState:
        payload = json.loads(
            (self.workflow_dir(workflow_id) / "state.json").read_text(encoding="utf-8")
        )
        return WorkflowState.from_dict(payload)

    def audit(self, workflow_id: str, event: dict[str, Any]) -> None:
        record = {"timestamp": now_iso(), "workflow_id": workflow_id, **redact(event)}
        with (self.workflow_dir(workflow_id) / "audit.jsonl").open(
            "a", encoding="utf-8"
        ) as stream:
            stream.write(json.dumps(record, sort_keys=True, separators=(",", ":")) + "\n")

    def write_stage_artifact(
        self, workflow_id: str, stage: str, attempt: int, output: dict[str, Any]
    ) -> tuple[str, str]:
        encoded = (json.dumps(redact(output), indent=2, sort_keys=True) + "\n").encode()
        digest = hashlib.sha256(encoded).hexdigest()
        relative = Path("stages") / f"{stage}-attempt-{attempt}.json"
        target = self.workflow_dir(workflow_id) / relative
        target.write_bytes(encoded)
        return f"sha256:{digest}", str(relative)

    def write_final_summary(self, state: WorkflowState, output: dict[str, Any]) -> str:
        target = self.workflow_dir(state.workflow_id) / "final-summary.json"
        target.write_text(
            json.dumps(redact(output), indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        return str(target)

    def rollback_artifacts(self, state: WorkflowState, reason: str) -> list[str]:
        moved: list[str] = []
        record = state.stage_records.get("implementation")
        if record and record.output_path:
            source = self.workflow_dir(state.workflow_id) / record.output_path
            if source.exists():
                destination = self.workflow_dir(state.workflow_id) / "rollback" / source.name
                shutil.move(str(source), destination)
                moved.append(str(destination.relative_to(self.workflow_dir(state.workflow_id))))
        manifest = self.workflow_dir(state.workflow_id) / "rollback" / "manifest.json"
        manifest.write_text(
            json.dumps(
                {"rolled_back_at": now_iso(), "reason": reason, "moved_artifacts": moved},
                indent=2,
                sort_keys=True,
            )
            + "\n",
            encoding="utf-8",
        )
        return moved

    def aggregate_metrics(self) -> dict[str, Any]:
        states: list[WorkflowState] = []
        for state_file in sorted(self.root.glob("*/state.json")):
            try:
                states.append(WorkflowState.from_dict(json.loads(state_file.read_text())))
            except (OSError, ValueError, TypeError):
                continue
        total = len(states)
        succeeded = sum(state.status == "SUCCEEDED" for state in states)
        retries = sum(int(state.metrics.get("retry_count", 0)) for state in states)
        rollbacks = sum(int(state.metrics.get("rollback_count", 0)) for state in states)
        replans = sum(int(state.metrics.get("replanning_count", 0)) for state in states)
        durations = []
        recoveries = []
        for state in states:
            if state.completed_at:
                from datetime import datetime

                started = datetime.fromisoformat(state.created_at.replace("Z", "+00:00"))
                ended = datetime.fromisoformat(state.completed_at.replace("Z", "+00:00"))
                durations.append((ended - started).total_seconds())
            recoveries.extend(state.metrics.get("recovery_durations_ms", []))
        return {
            "workflow_count": total,
            "success_rate": round(succeeded / total, 4) if total else 0.0,
            "retry_frequency_per_workflow": round(retries / total, 4) if total else 0.0,
            "rollback_frequency_per_workflow": round(rollbacks / total, 4) if total else 0.0,
            "replanning_frequency_per_workflow": round(replans / total, 4) if total else 0.0,
            "mttr_ms": round(sum(recoveries) / len(recoveries), 3) if recoveries else 0.0,
            "average_end_to_end_latency_seconds": (
                round(sum(durations) / len(durations), 3) if durations else 0.0
            ),
        }

