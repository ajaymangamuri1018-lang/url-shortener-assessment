from __future__ import annotations

import hashlib
import json
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from agentic.models import StageRecord, WorkflowState, now_iso
from agentic.policies import PolicyEngine, PolicyViolation, ToolRunner
from agentic.providers import AgentProvider, DeterministicAgentProvider
from agentic.scenarios import get_scenario
from agentic.stages import (
    ApprovalRejected,
    ApprovalRequired,
    PermanentStageError,
    ReplanRequested,
    RetryableStageError,
    StageContext,
    StageFunction,
    fallback_architecture_review,
)
from agentic.store import ArtifactStore


@dataclass(frozen=True, slots=True)
class StageDefinition:
    name: str
    role: str
    depends_on: tuple[str, ...]
    required_outputs: tuple[str, ...]
    max_retries: int = 2
    fallback: StageFunction | None = None


@dataclass(slots=True)
class ExecutionOutcome:
    stage: str
    kind: str
    attempts: int
    retries: int
    started_at: str
    ended_at: str
    duration_ms: float
    input_fingerprint: str
    output: dict[str, Any] | None = None
    error: str | None = None
    fallback_used: bool = False
    gate: str | None = None
    details: dict[str, Any] | None = None
    replan_from: str | None = None
    recovery_duration_ms: float | None = None


DEFINITIONS = (
    StageDefinition("intake", "Requirement Intake", (), ("request", "classification")),
    StageDefinition("requirement_analysis", "Requirement Analyst", ("intake",), ("normalized_requirement", "acceptance_criteria")),
    StageDefinition("repository_exploration", "Repository Explorer", ("requirement_analysis",), ("selected_files", "impact_summary")),
    StageDefinition("clarification_gate", "Human Clarification Gate", ("requirement_analysis",), ("open_questions", "clarification")),
    StageDefinition("planning", "Dependency Planner", ("repository_exploration", "clarification_gate"), ("task_graph", "parallel_paths")),
    StageDefinition("architecture_review", "Architect", ("planning",), ("architecture", "decisions"), fallback=fallback_architecture_review),
    StageDefinition("architecture_approval", "Human Architecture Gate", ("architecture_review",), ("approval",)),
    StageDefinition("implementation", "Implementer", ("architecture_approval",), ("change_manifest", "generated_artifacts")),
    StageDefinition("test_planning", "Test Engineer", ("architecture_approval",), ("test_plan",)),
    StageDefinition("documentation", "Documentation Agent", ("implementation",), ("documentation",)),
    StageDefinition("test_execution", "Test Executor", ("implementation", "test_planning"), ("test_result", "validation_results")),
    StageDefinition("security_review", "Security Reviewer", ("implementation",), ("security_review",)),
    StageDefinition("code_review", "Code Reviewer", ("implementation", "test_execution"), ("code_review",)),
    StageDefinition("validation", "Release Validator", ("documentation", "test_execution", "security_review", "code_review"), ("validation",)),
    StageDefinition("release_approval", "Human Release Gate", ("validation",), ("approval",)),
    StageDefinition("release_readiness", "Release Reviewer", ("release_approval",), ("release_readiness",)),
    StageDefinition("summary", "Summary Agent", ("release_readiness",), ("final_engineering_summary",)),
)


class Orchestrator:
    def __init__(
        self,
        *,
        workspace: Path | str,
        artifact_root: Path | str = "artifacts",
        policy: PolicyEngine | None = None,
        provider: AgentProvider | None = None,
    ):
        self.workspace = Path(workspace).resolve()
        self.store = ArtifactStore(artifact_root)
        self.policy = policy or PolicyEngine()
        self.provider = provider or DeterministicAgentProvider()
        self.definitions = {definition.name: definition for definition in DEFINITIONS}
        self.order = [definition.name for definition in DEFINITIONS]

    def create(
        self,
        scenario_name: str,
        *,
        request: str | None = None,
        scenario_config: dict[str, Any] | None = None,
    ) -> WorkflowState:
        config = scenario_config or get_scenario(scenario_name)
        selected_request = (request or config["request"]).strip()
        if not selected_request:
            raise ValueError("requirement cannot be empty")
        state = WorkflowState(
            workflow_id=f"wf-{uuid.uuid4().hex[:12]}",
            scenario=scenario_name,
            request=selected_request,
            workspace=str(self.workspace),
            scenario_config=config,
            stage_records={name: StageRecord() for name in self.order},
        )
        self.store.create(state)
        return state

    def load(self, workflow_id: str) -> WorkflowState:
        return self.store.load(workflow_id)

    def _context_for(self, state: WorkflowState, stage: str) -> dict[str, Any]:
        common = {
            "workflow_id": state.workflow_id,
            "requirement_version": state.requirement_version,
            "request": state.request,
            "scenario": state.scenario,
        }
        mapping: dict[str, dict[str, Any]] = {
            "requirement_analysis": {},
            "repository_exploration": {"normalized_requirement": state.normalized_requirement},
            "clarification_gate": {"questions": state.open_questions, "approvals": state.approvals},
            "planning": {"normalized_requirement": state.normalized_requirement, "selected_files": state.selected_files},
            "architecture_review": {"task_graph": state.task_graph, "risks": state.risks},
            "architecture_approval": {"architecture": state.stage_outputs.get("architecture_review", {})},
            "implementation": {"task_graph": state.task_graph, "selected_files": state.selected_files, "decisions": state.decisions},
            "test_planning": {"acceptance_criteria": state.acceptance_criteria},
            "test_execution": {"test_plan": state.stage_outputs.get("test_planning", {})},
            "security_review": {"change_manifest": state.stage_outputs.get("implementation", {}).get("change_manifest", {})},
            "code_review": {"implementation": state.stage_outputs.get("implementation", {}), "tests": state.stage_outputs.get("test_execution", {})},
            "documentation": {"generated_artifacts": state.generated_artifacts},
            "validation": {"validation_results": state.validation_results},
            "release_approval": {"validation": state.stage_outputs.get("validation", {})},
            "release_readiness": {"approval": state.latest_approval("release")},
            "summary": {"assumptions": state.assumptions, "risks": state.risks, "validation_results": state.validation_results},
        }
        context = {**common, **mapping.get(stage, {})}
        encoded = json.dumps(context, sort_keys=True, default=str)
        if len(encoded) > 12_000:
            context = {**common, "context_summary": "Detailed upstream artifacts pruned; use artifact IDs in stage records", "stage_record_ids": {name: record.output_artifact_id for name, record in state.stage_records.items() if record.output_artifact_id}}
        return context

    @staticmethod
    def _fingerprint(context: dict[str, Any]) -> str:
        encoded = json.dumps(context, sort_keys=True, default=str, separators=(",", ":")).encode()
        return hashlib.sha256(encoded).hexdigest()

    def _execute_one(self, state: WorkflowState, definition: StageDefinition) -> ExecutionOutcome:
        context = self._context_for(state, definition.name)
        fingerprint = self._fingerprint(context)
        started_at = now_iso()
        started = time.monotonic()
        retry_started: float | None = None
        transient_count = int(
            state.scenario_config.get("simulate", {})
            .get("transient_failures", {})
            .get(definition.name, 0)
        )
        for attempt in range(1, definition.max_retries + 2):
            try:
                if state.scenario_config.get("simulate", {}).get("permanent_failure_stage") == definition.name:
                    raise PermanentStageError(f"simulated permanent failure in {definition.name}")
                if attempt <= transient_count:
                    raise RetryableStageError(f"simulated transient failure in {definition.name}")
                stage_context = StageContext(
                    state=state,
                    workspace=self.workspace,
                    attempt=attempt,
                    context=context,
                    tool_runner=ToolRunner(self.policy, self.workspace),
                )
                output = self.provider.execute(definition.name, stage_context)
                missing = [name for name in definition.required_outputs if name not in output]
                if missing:
                    raise PermanentStageError(
                        f"exit gate missing required outputs: {', '.join(missing)}"
                    )
                self.policy.check_stage_output(output)
                return ExecutionOutcome(
                    stage=definition.name,
                    kind="success",
                    attempts=attempt,
                    retries=attempt - 1,
                    started_at=started_at,
                    ended_at=now_iso(),
                    duration_ms=round((time.monotonic() - started) * 1000, 3),
                    input_fingerprint=fingerprint,
                    output=output,
                    recovery_duration_ms=(
                        round((time.monotonic() - retry_started) * 1000, 3)
                        if retry_started is not None
                        else None
                    ),
                )
            except RetryableStageError as exc:
                retry_started = retry_started or time.monotonic()
                if attempt <= definition.max_retries:
                    continue
                if definition.fallback:
                    try:
                        fallback_context = StageContext(
                            state=state,
                            workspace=self.workspace,
                            attempt=attempt,
                            context=context,
                            tool_runner=ToolRunner(self.policy, self.workspace),
                        )
                        output = definition.fallback(fallback_context)
                        missing = [name for name in definition.required_outputs if name not in output]
                        if missing:
                            raise PermanentStageError("fallback failed its exit gate")
                        self.policy.check_stage_output(output)
                        return ExecutionOutcome(
                            stage=definition.name,
                            kind="success",
                            attempts=attempt,
                            retries=definition.max_retries,
                            started_at=started_at,
                            ended_at=now_iso(),
                            duration_ms=round((time.monotonic() - started) * 1000, 3),
                            input_fingerprint=fingerprint,
                            output=output,
                            fallback_used=True,
                            recovery_duration_ms=round((time.monotonic() - retry_started) * 1000, 3),
                        )
                    except Exception as fallback_error:
                        exc = RetryableStageError(f"{exc}; fallback failed: {fallback_error}")
                return ExecutionOutcome(
                    stage=definition.name,
                    kind="failed",
                    attempts=attempt,
                    retries=definition.max_retries,
                    started_at=started_at,
                    ended_at=now_iso(),
                    duration_ms=round((time.monotonic() - started) * 1000, 3),
                    input_fingerprint=fingerprint,
                    error=str(exc),
                )
            except ApprovalRequired as exc:
                return ExecutionOutcome(
                    stage=definition.name,
                    kind="approval_required",
                    attempts=attempt,
                    retries=attempt - 1,
                    started_at=started_at,
                    ended_at=now_iso(),
                    duration_ms=round((time.monotonic() - started) * 1000, 3),
                    input_fingerprint=fingerprint,
                    error=str(exc),
                    gate=exc.gate,
                    details=exc.details,
                )
            except ApprovalRejected as exc:
                return ExecutionOutcome(
                    stage=definition.name,
                    kind="rejected",
                    attempts=attempt,
                    retries=attempt - 1,
                    started_at=started_at,
                    ended_at=now_iso(),
                    duration_ms=round((time.monotonic() - started) * 1000, 3),
                    input_fingerprint=fingerprint,
                    error=str(exc),
                    gate=exc.gate,
                )
            except ReplanRequested as exc:
                return ExecutionOutcome(
                    stage=definition.name,
                    kind="replan",
                    attempts=attempt,
                    retries=attempt - 1,
                    started_at=started_at,
                    ended_at=now_iso(),
                    duration_ms=round((time.monotonic() - started) * 1000, 3),
                    input_fingerprint=fingerprint,
                    error=exc.reason,
                    replan_from=exc.from_stage,
                )
            except PolicyViolation as exc:
                return ExecutionOutcome(
                    stage=definition.name,
                    kind="policy_stop",
                    attempts=attempt,
                    retries=attempt - 1,
                    started_at=started_at,
                    ended_at=now_iso(),
                    duration_ms=round((time.monotonic() - started) * 1000, 3),
                    input_fingerprint=fingerprint,
                    error=str(exc),
                )
            except PermanentStageError as exc:
                return ExecutionOutcome(
                    stage=definition.name,
                    kind="failed",
                    attempts=attempt,
                    retries=attempt - 1,
                    started_at=started_at,
                    ended_at=now_iso(),
                    duration_ms=round((time.monotonic() - started) * 1000, 3),
                    input_fingerprint=fingerprint,
                    error=str(exc),
                )

        raise AssertionError("stage retry loop terminated unexpectedly")

    def _descendants(self, stage: str) -> set[str]:
        result = {stage}
        changed = True
        while changed:
            changed = False
            for name, definition in self.definitions.items():
                if name not in result and any(dependency in result for dependency in definition.depends_on):
                    result.add(name)
                    changed = True
        return result

    def _invalidate_from(self, state: WorkflowState, stage: str) -> None:
        for name in self._descendants(stage):
            record = state.stage_records[name]
            if record.output_artifact_id and record.output_artifact_id not in state.stale_artifact_ids:
                state.stale_artifact_ids.append(record.output_artifact_id)
            state.stage_records[name] = StageRecord(status="PENDING")
            state.stage_outputs.pop(name, None)
        self._rebuild_derived_state(state)

    def _rebuild_derived_state(self, state: WorkflowState) -> None:
        state.normalized_requirement = {}
        state.assumptions = []
        state.open_questions = []
        state.acceptance_criteria = []
        state.selected_files = []
        state.decisions = []
        state.task_graph = []
        state.generated_artifacts = []
        state.validation_results = []
        state.risks = []
        for name in self.order:
            if state.stage_records[name].status == "SUCCEEDED" and name in state.stage_outputs:
                state.apply_stage_output(name, state.stage_outputs[name])

    def _rollback_or_fail(self, state: WorkflowState, error: str) -> None:
        if state.stage_records["implementation"].status == "SUCCEEDED":
            state.rollback_paths.extend(self.store.rollback_artifacts(state, error))
            state.metrics["rollback_count"] = int(state.metrics.get("rollback_count", 0)) + 1
            state.status = "ROLLED_BACK"
        else:
            state.status = "FAILED"
        state.completed_at = now_iso()

    def _commit(self, state: WorkflowState, outcome: ExecutionOutcome) -> bool:
        record = state.stage_records[outcome.stage]
        record.attempts = outcome.attempts
        record.started_at = outcome.started_at
        record.ended_at = outcome.ended_at
        record.duration_ms = outcome.duration_ms
        record.input_fingerprint = outcome.input_fingerprint
        record.error = outcome.error
        record.fallback_used = outcome.fallback_used
        state.metrics["retry_count"] = int(state.metrics.get("retry_count", 0)) + outcome.retries
        if outcome.recovery_duration_ms is not None:
            state.metrics.setdefault("recovery_durations_ms", []).append(outcome.recovery_duration_ms)

        base_event = {
            "stage": outcome.stage,
            "agent_name": self.definitions[outcome.stage].role,
            "started_at": outcome.started_at,
            "ended_at": outcome.ended_at,
            "duration_ms": outcome.duration_ms,
            "retry_number": outcome.retries,
            "input_fingerprint": outcome.input_fingerprint,
            "dependency_artifacts": [
                state.stage_records[dependency].output_artifact_id
                for dependency in self.definitions[outcome.stage].depends_on
            ],
        }
        if outcome.kind == "success":
            assert outcome.output is not None
            artifact_id, path = self.store.write_stage_artifact(
                state.workflow_id, outcome.stage, outcome.attempts, outcome.output
            )
            record.status = "SUCCEEDED"
            record.output_artifact_id = artifact_id
            record.output_path = path
            state.apply_stage_output(outcome.stage, outcome.output)
            for call in outcome.output.get("_tool_calls", []):
                state.metrics["tool_call_count"] = int(state.metrics.get("tool_call_count", 0)) + 1
                self.store.audit(state.workflow_id, {"event": "tool_call", "stage": outcome.stage, **call})
            self.store.audit(
                state.workflow_id,
                {
                    "event": "stage_completed",
                    **base_event,
                    "status": "SUCCEEDED",
                    "output_artifact_id": artifact_id,
                    "fallback_used": outcome.fallback_used,
                    "provider": self.provider.name,
                    "exit_gate": outcome.output.get("exit_gate", {}),
                },
            )
            if outcome.stage == "summary":
                self.store.write_final_summary(state, outcome.output["final_engineering_summary"])
            return True
        if outcome.kind == "approval_required":
            record.status = "WAITING_APPROVAL"
            state.pending_approval = {"gate": outcome.gate, "stage": outcome.stage, **(outcome.details or {})}
            state.status = "NEEDS_CLARIFICATION" if outcome.gate == "clarification" else "WAITING_FOR_APPROVAL"
            self.store.audit(state.workflow_id, {"event": "approval_required", **base_event, "gate": outcome.gate, "details": outcome.details})
            return False
        if outcome.kind == "rejected":
            record.status = "SAFE_STOPPED"
            state.status = "SAFE_STOPPED"
            state.completed_at = now_iso()
            self.store.audit(state.workflow_id, {"event": "approval_rejected_safe_stop", **base_event, "gate": outcome.gate, "error": outcome.error})
            return False
        if outcome.kind == "policy_stop":
            record.status = "SAFE_STOPPED"
            state.status = "SAFE_STOPPED"
            state.completed_at = now_iso()
            self.store.audit(state.workflow_id, {"event": "policy_safe_stop", **base_event, "error": outcome.error})
            return False
        if outcome.kind == "replan":
            state.metrics["replanning_count"] = int(state.metrics.get("replanning_count", 0)) + 1
            self._invalidate_from(state, outcome.replan_from or outcome.stage)
            self.store.audit(state.workflow_id, {"event": "dynamic_replan", **base_event, "from_stage": outcome.replan_from, "reason": outcome.error, "stale_artifact_ids": state.stale_artifact_ids})
            return True

        record.status = "FAILED"
        self._rollback_or_fail(state, outcome.error or "stage failed")
        self.store.audit(state.workflow_id, {"event": "stage_failed", **base_event, "status": state.status, "error": outcome.error, "rollback_paths": state.rollback_paths})
        return False

    def run(self, state: WorkflowState) -> WorkflowState:
        if state.status in {"SUCCEEDED", "FAILED", "ROLLED_BACK", "SAFE_STOPPED"}:
            return state
        state.status = "RUNNING"
        state.pending_approval = None
        self.store.save(state)
        while True:
            ready = []
            for name in self.order:
                record = state.stage_records[name]
                if record.status != "PENDING":
                    continue
                if all(state.stage_records[dependency].status == "SUCCEEDED" for dependency in self.definitions[name].depends_on):
                    ready.append(name)
            if not ready:
                if all(record.status == "SUCCEEDED" for record in state.stage_records.values()):
                    state.status = "SUCCEEDED"
                    state.current_stage = None
                    state.completed_at = now_iso()
                    self.store.audit(state.workflow_id, {"event": "workflow_completed", "status": state.status, "metrics": state.metrics})
                elif state.status == "RUNNING":
                    state.status = "FAILED"
                    state.completed_at = now_iso()
                    self.store.audit(state.workflow_id, {"event": "workflow_deadlock", "status": state.status})
                self.store.save(state)
                return state

            state.current_stage = ",".join(ready)
            outcomes: list[ExecutionOutcome] = []
            with ThreadPoolExecutor(max_workers=min(4, len(ready))) as executor:
                futures = {
                    executor.submit(self._execute_one, state, self.definitions[name]): name
                    for name in ready
                }
                for future in as_completed(futures):
                    outcomes.append(future.result())
            should_continue = True
            for outcome in sorted(outcomes, key=lambda item: self.order.index(item.stage)):
                should_continue = self._commit(state, outcome) and should_continue
            self.store.save(state)
            if not should_continue:
                return state

    def approve(
        self,
        state: WorkflowState,
        gate: str,
        *,
        actor: str,
        decision: str = "approved",
        reason: str,
    ) -> WorkflowState:
        if gate not in {"clarification", "architecture", "release"}:
            raise ValueError("unknown approval gate")
        if decision not in {"approved", "rejected"}:
            raise ValueError("decision must be approved or rejected")
        if not actor.strip() or not reason.strip():
            raise ValueError("approval actor and reason are required")
        prerequisite = {
            "clarification": "requirement_analysis",
            "architecture": "architecture_review",
            "release": "validation",
        }[gate]
        if state.stage_records[prerequisite].status != "SUCCEEDED":
            raise ValueError(f"{gate} cannot be decided before {prerequisite} succeeds")
        approval = {
            "gate": gate,
            "decision": decision,
            "actor": actor.strip(),
            "reason": reason.strip(),
            "timestamp": now_iso(),
            "requirement_version": state.requirement_version,
            "evidence_artifact": state.stage_records[prerequisite].output_artifact_id,
        }
        state.approvals.append(approval)
        self.store.audit(state.workflow_id, {"event": "human_approval", **approval})
        if decision == "rejected":
            state.status = "SAFE_STOPPED"
            state.completed_at = now_iso()
        else:
            gate_stage = {
                "clarification": "clarification_gate",
                "architecture": "architecture_approval",
                "release": "release_approval",
            }[gate]
            if state.stage_records[gate_stage].status == "WAITING_APPROVAL":
                state.stage_records[gate_stage].status = "PENDING"
            state.status = "RUNNING"
            state.pending_approval = None
        self.store.save(state)
        return state

    def revise_requirement(self, state: WorkflowState, new_requirement: str) -> WorkflowState:
        if not new_requirement.strip():
            raise ValueError("new requirement cannot be empty")
        state.requirement_history.append(
            {
                "version": state.requirement_version,
                "request": state.request,
                "superseded_at": now_iso(),
            }
        )
        state.requirement_version += 1
        state.request = new_requirement.strip()
        state.scenario_config["request"] = state.request
        state.completed_at = None
        state.pending_approval = None
        state.status = "RUNNING"
        self._invalidate_from(state, "intake")
        self.store.audit(state.workflow_id, {"event": "requirement_revised", "version": state.requirement_version, "request": state.request, "stale_artifact_ids": state.stale_artifact_ids})
        self.store.save(state)
        return state
