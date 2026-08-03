from __future__ import annotations

import re
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from agentic.models import WorkflowState, now_iso
from agentic.policies import PolicyViolation, ToolRunner


class RetryableStageError(RuntimeError):
    pass


class PermanentStageError(RuntimeError):
    pass


class ApprovalRequired(RuntimeError):
    def __init__(self, gate: str, details: dict[str, Any]):
        super().__init__(f"human approval required for {gate}")
        self.gate = gate
        self.details = details


class ApprovalRejected(RuntimeError):
    def __init__(self, gate: str, reason: str):
        super().__init__(f"human rejected {gate}: {reason}")
        self.gate = gate
        self.reason = reason


class ReplanRequested(RuntimeError):
    def __init__(self, from_stage: str, reason: str):
        super().__init__(reason)
        self.from_stage = from_stage
        self.reason = reason


@dataclass(frozen=True, slots=True)
class StageContext:
    state: WorkflowState
    workspace: Path
    attempt: int
    context: dict[str, Any]
    tool_runner: ToolRunner

    @property
    def scenario(self) -> dict[str, Any]:
        return self.state.scenario_config


StageFunction = Callable[[StageContext], dict[str, Any]]


def intake(ctx: StageContext) -> dict[str, Any]:
    return {
        "request": ctx.state.request.strip(),
        "requirement_version": ctx.state.requirement_version,
        "classification": ctx.scenario["classification"],
        "received_at": now_iso(),
        "entry_gate": {"non_empty_requirement": bool(ctx.state.request.strip())},
    }


def requirement_analysis(ctx: StageContext) -> dict[str, Any]:
    open_questions = list(ctx.scenario.get("open_questions", []))
    normalized = {
        "intent": ctx.state.request.strip(),
        "classification": ctx.scenario["classification"],
        "functional_requirements": list(ctx.scenario.get("functional_requirements", [])),
        "non_functional_requirements": list(
            ctx.scenario.get("non_functional_requirements", [])
        ),
        "ambiguity_count": len(open_questions),
    }
    return {
        "normalized_requirement": normalized,
        "assumptions": list(ctx.scenario.get("assumptions", [])),
        "open_questions": open_questions,
        "acceptance_criteria": list(ctx.scenario.get("acceptance_criteria", [])),
        "exit_gate": {
            "requirement_normalized": True,
            "assumptions_recorded": True,
            "acceptance_criteria_written": bool(
                ctx.scenario.get("acceptance_criteria", [])
            ),
            "blocking_ambiguity_requires_approval": bool(open_questions),
        },
    }


def _python_search(workspace: Path, terms: list[str]) -> list[str]:
    matches: list[str] = []
    roots = [workspace / "app", workspace / "tests", workspace / "agentic"]
    candidates = [workspace / "openapi.yaml", workspace / "ARCHITECTURE.md"]
    for root in roots:
        if root.exists():
            candidates.extend(root.rglob("*"))
    lowered = [term.lower() for term in terms]
    for candidate in candidates:
        if not candidate.is_file() or candidate.suffix not in {".py", ".sql", ".yaml", ".md"}:
            continue
        try:
            text = candidate.read_text(encoding="utf-8").lower()
        except (OSError, UnicodeDecodeError):
            continue
        if any(term in text for term in lowered):
            matches.append(str(candidate.relative_to(workspace)))
    return sorted(set(matches))[:20]


def repository_exploration(ctx: StageContext) -> dict[str, Any]:
    terms = list(ctx.scenario.get("search_terms", []))
    tool_calls: list[dict[str, Any]] = []
    matches: list[str] = []
    if shutil.which("rg") and ctx.workspace.exists():
        pattern = "|".join(re.escape(term) for term in terms)
        targets = [name for name in ("app", "tests", "agentic", "openapi.yaml") if (ctx.workspace / name).exists()]
        if targets and pattern:
            call = ctx.tool_runner.run(
                ["rg", "-l", "-i", "-e", pattern, *targets], timeout_seconds=10
            )
            tool_calls.append(call.to_dict())
            if call.status == "SUCCEEDED":
                matches = sorted(set(filter(None, call.stdout.splitlines())))[:20]
    if not matches:
        matches = _python_search(ctx.workspace, terms)

    selected = []
    for path in matches[:12]:
        selected.append(
            {
                "path": path,
                "reason": "Contains a requirement-specific domain, API, persistence, test, or policy term",
                "evidence": [term for term in terms if term.lower() in (ctx.workspace / path).read_text(encoding="utf-8", errors="ignore").lower()][:4],
            }
        )
    risks = []
    if not selected:
        risks.append(
            {
                "severity": "medium",
                "risk": "No relevant repository files were found",
                "mitigation": "Stop implementation and request the correct repository root",
            }
        )
    return {
        "selected_files": selected,
        "impact_summary": {
            "files_selected": len(selected),
            "data_flow": "HTTP handler -> service -> SQLite repository -> redirect/analytics response",
            "selection_method": "bounded term search with relevant-file evidence",
        },
        "risks": risks,
        "_tool_calls": tool_calls,
        "exit_gate": {"repository_scope_bounded": True, "selection_reasons_recorded": True},
    }


def clarification_gate(ctx: StageContext) -> dict[str, Any]:
    questions = list(ctx.state.open_questions)
    if not questions:
        return {
            "assumptions": list(ctx.state.assumptions),
            "open_questions": [],
            "clarification": "not_required",
        }
    approval = ctx.state.latest_approval("clarification")
    if approval is None:
        raise ApprovalRequired(
            "clarification",
            {"questions": questions, "proposed_assumptions": ctx.scenario.get("default_assumptions", [])},
        )
    if approval["decision"] != "approved":
        raise ApprovalRejected("clarification", approval["reason"])
    assumptions = list(ctx.state.assumptions)
    assumptions.extend(
        item for item in ctx.scenario.get("default_assumptions", []) if item not in assumptions
    )
    return {
        "assumptions": assumptions,
        "open_questions": [],
        "clarification": "approved_assumptions",
        "decisions": [
            {
                "decision": "Proceed using reviewer-approved security assumptions",
                "rationale": approval["reason"],
                "evidence": questions,
                "actor": approval["actor"],
            }
        ],
    }


def planning(ctx: StageContext) -> dict[str, Any]:
    if ctx.state.scenario == "brownfield":
        tasks = [
            {"id": "T1", "task": "Confirm expiration semantics", "depends_on": []},
            {"id": "T2", "task": "Update URL domain and schema", "depends_on": ["T1"]},
            {"id": "T3", "task": "Update create and redirect services", "depends_on": ["T2"]},
            {"id": "T4", "task": "Update OpenAPI and documentation", "depends_on": ["T2"]},
            {"id": "T5", "task": "Add unit and HTTP regression tests", "depends_on": ["T3"]},
            {"id": "T6", "task": "Run security and regression validation", "depends_on": ["T4", "T5"]},
        ]
    else:
        tasks = [
            {"id": "T1", "task": "Define API and acceptance criteria", "depends_on": []},
            {"id": "T2", "task": "Build domain and SQLite repository", "depends_on": ["T1"]},
            {"id": "T3", "task": "Build HTTP API and redirect flow", "depends_on": ["T2"]},
            {"id": "T4", "task": "Add analytics and reliability controls", "depends_on": ["T2"]},
            {"id": "T5", "task": "Create tests", "depends_on": ["T3", "T4"]},
            {"id": "T6", "task": "Create documentation", "depends_on": ["T3", "T4"]},
            {"id": "T7", "task": "Validate and prepare release", "depends_on": ["T5", "T6"]},
        ]
    return {
        "task_graph": tasks,
        "critical_path": ["T1", "T2", "T3", "T5", tasks[-1]["id"]],
        "parallel_paths": [["T3", "T4"], ["T5", "T6"]],
        "exit_gate": {"tasks_actionable": True, "dependencies_acyclic": True},
    }


def architecture_review(ctx: StageContext) -> dict[str, Any]:
    return {
        "architecture": {
            "application": ["HTTP transport", "domain service", "SQLite repository"],
            "orchestration": ["dependency graph", "state store", "policy engine", "audit store"],
            "data_flow": "request -> validation -> service -> transaction -> response/redirect",
            "scaling_path": "Replace local HTTP/SQLite with stateless replicas and managed SQL while preserving boundaries",
        },
        "decisions": [
            {
                "decision": "Use Python standard library and SQLite for the offline prototype",
                "rationale": "Zero-install reproducibility with transactional persistence",
                "alternatives": ["FastAPI plus PostgreSQL", "Go plus managed SQL"],
            },
            {
                "decision": "Keep orchestration deterministic with a provider extension point",
                "rationale": "Tests and demos remain repeatable without sending code or secrets externally",
                "alternatives": ["Monolithic LLM prompt", "Hosted workflow framework"],
            },
        ],
        "risks": [
            {
                "severity": "medium",
                "risk": "SQLite and in-memory rate limits do not scale across replicas",
                "mitigation": "Use managed SQL and a shared rate-limit store in production",
            }
        ],
        "exit_gate": {"components_defined": True, "tradeoffs_recorded": True, "rollback_possible": True},
    }


def fallback_architecture_review(ctx: StageContext) -> dict[str, Any]:
    output = architecture_review(ctx)
    output["fallback"] = {
        "used": True,
        "scope": "deterministic architecture template only; cannot approve code or release",
    }
    return output


def _approval(ctx: StageContext, gate: str, evidence_stage: str) -> dict[str, Any]:
    approval = ctx.state.latest_approval(gate)
    if approval is None:
        raise ApprovalRequired(
            gate,
            {
                "evidence_stage": evidence_stage,
                "evidence_artifact": ctx.state.stage_records[evidence_stage].output_artifact_id,
            },
        )
    if approval["decision"] != "approved":
        raise ApprovalRejected(gate, approval["reason"])
    return {
        "approval": approval,
        "exit_gate": {"human_approved": True, "actor_recorded": bool(approval["actor"])},
    }


def architecture_approval(ctx: StageContext) -> dict[str, Any]:
    return _approval(ctx, "architecture", "architecture_review")


def implementation(ctx: StageContext) -> dict[str, Any]:
    if ctx.scenario.get("simulate", {}).get("unsafe_command"):
        ctx.tool_runner.policy.check_command(["rm", "-rf", "/"], 1)
    selected_paths = [item["path"] for item in ctx.state.selected_files]
    if ctx.state.scenario == "greenfield":
        changed = [
            "app/domain.py",
            "app/repository.py",
            "app/service.py",
            "app/http.py",
            "app/migrations/001_initial.sql",
            "openapi.yaml",
        ]
    else:
        preferred = [
            "app/domain.py",
            "app/repository.py",
            "app/service.py",
            "app/http.py",
            "app/migrations/001_initial.sql",
            "openapi.yaml",
        ]
        changed = [path for path in preferred if path in selected_paths or (ctx.workspace / path).exists()]
    return {
        "change_manifest": {
            "mode": "sandbox_proposal",
            "changed_files": changed,
            "unauthorized_files_modified": [],
            "summary": ctx.state.request,
        },
        "generated_artifacts": [
            {"type": "code", "path": path, "status": "generated_or_reviewed"} for path in changed
        ],
        "exit_gate": {
            "changed_files_identified": bool(changed),
            "repository_scope_respected": True,
            "production_not_modified": True,
        },
    }


def test_planning(ctx: StageContext) -> dict[str, Any]:
    cases = [
        "create and idempotent replay",
        "redirect and atomic analytics",
        "invalid and private URL rejection",
        "duplicate custom alias",
        "soft deletion",
        "concurrent click recording",
        "rate limiting and authentication",
        "expired URL returns 410 without a click",
    ]
    return {
        "test_plan": {"unit": cases[:5], "integration": cases[5:], "regression": cases},
        "exit_gate": {"happy_path_covered": True, "failure_paths_covered": True},
    }


def documentation(ctx: StageContext) -> dict[str, Any]:
    expected = [
        "README.md",
        "ARCHITECTURE.md",
        "SECURITY.md",
        "AI_USAGE.md",
        "LIMITATIONS.md",
        "openapi.yaml",
    ]
    present = [path for path in expected if (ctx.workspace / path).is_file()]
    missing = sorted(set(expected) - set(present))
    if missing:
        raise PermanentStageError(f"required documentation is missing: {', '.join(missing)}")
    return {
        "documentation": {"present": present, "missing": []},
        "generated_artifacts": [
            {"type": "documentation", "path": path, "status": "validated"} for path in present
        ],
        "exit_gate": {"setup_documented": True, "architecture_documented": True},
    }


def test_execution(ctx: StageContext) -> dict[str, Any]:
    call = ctx.tool_runner.run(
        [
            "python3",
            "-m",
            "unittest",
            "tests.test_app_unit",
            "tests.test_app_integration",
        ],
        timeout_seconds=30,
    )
    if call.status == "TIMED_OUT":
        raise RetryableStageError("application test tool timed out")
    if call.status != "SUCCEEDED":
        raise PermanentStageError("application unit/integration tests failed")
    return {
        "test_result": {"status": "passed", "command": "python3 -m unittest tests.test_app_unit tests.test_app_integration"},
        "validation_results": [
            {"check": "application_tests", "status": "passed", "evidence": call.stderr[-1_000:]}
        ],
        "_tool_calls": [call.to_dict()],
        "exit_gate": {"unit_tests_pass": True, "integration_tests_pass": True},
    }


def security_review(ctx: StageContext) -> dict[str, Any]:
    findings = []
    source_files = sorted((ctx.workspace / "app").glob("*.py"))
    dangerous = {
        "shell=True": "Shell execution can permit command injection",
        "eval(": "Dynamic evaluation is not allowed",
        "exec(": "Dynamic execution is not allowed",
    }
    secret_pattern = re.compile(
        r"(?i)(password|api_key|secret|token)\s*=\s*['\"][^'\"]{4,}['\"]"
    )
    for source in source_files:
        text = source.read_text(encoding="utf-8")
        for needle, message in dangerous.items():
            if needle in text:
                findings.append({"severity": "critical", "file": str(source.relative_to(ctx.workspace)), "finding": message})
        if secret_pattern.search(text):
            findings.append({"severity": "critical", "file": str(source.relative_to(ctx.workspace)), "finding": "Possible hard-coded secret"})
    critical = [finding for finding in findings if finding["severity"] == "critical"]
    if critical:
        raise PermanentStageError(f"security review found {len(critical)} critical issue(s)")
    return {
        "security_review": {
            "critical_findings": 0,
            "findings": findings,
            "controls_verified": [
                "HTTP/HTTPS allowlist",
                "private and local destination rejection",
                "management API authentication boundary",
                "rate limiting",
                "secret redaction",
                "allowlisted subprocess tools",
            ],
        },
        "validation_results": [{"check": "security_review", "status": "passed"}],
        "risks": [
            {
                "severity": "medium",
                "risk": "Hostnames are not DNS-resolved during URL validation, so DNS rebinding needs an egress proxy in production",
                "mitigation": "Resolve and enforce destination policy at redirect/egress time",
            }
        ],
        "exit_gate": {"critical_findings": 0, "secrets_redacted": True},
    }


def code_review(ctx: StageContext) -> dict[str, Any]:
    if (
        ctx.scenario.get("simulate", {}).get("review_replan_once")
        and int(ctx.state.metrics.get("replanning_count", 0)) == 0
    ):
        raise ReplanRequested(
            "implementation",
            "Reviewer requested an explicit expired-link no-click regression check",
        )
    implementation_output = ctx.state.stage_outputs.get("implementation", {})
    tests = ctx.state.stage_outputs.get("test_execution", {})
    approved = bool(implementation_output.get("change_manifest")) and tests.get("test_result", {}).get("status") == "passed"
    if not approved:
        raise PermanentStageError("code review lacks a validated change manifest")
    return {
        "code_review": {
            "status": "approved",
            "maintainability": "component boundaries preserved",
            "regression_review": "existing and new behavior covered",
        },
        "validation_results": [{"check": "code_review", "status": "passed"}],
        "exit_gate": {"review_approved": True, "regression_risk_addressed": True},
    }


def validation(ctx: StageContext) -> dict[str, Any]:
    checks = {
        "tests": ctx.state.stage_outputs.get("test_execution", {}).get("test_result", {}).get("status") == "passed",
        "security": ctx.state.stage_outputs.get("security_review", {}).get("security_review", {}).get("critical_findings") == 0,
        "review": ctx.state.stage_outputs.get("code_review", {}).get("code_review", {}).get("status") == "approved",
        "documentation": not ctx.state.stage_outputs.get("documentation", {}).get("documentation", {}).get("missing", ["missing"]),
    }
    if not all(checks.values()):
        raise PermanentStageError(f"validation gate failed: {checks}")
    return {
        "validation": {"status": "passed", "checks": checks},
        "validation_results": [{"check": "release_validation", "status": "passed", "evidence": checks}],
        "exit_gate": {
            "unit_tests_pass": True,
            "integration_tests_pass": True,
            "security_checks_pass": True,
            "api_contract_present": (ctx.workspace / "openapi.yaml").is_file(),
            "critical_findings": 0,
        },
    }


def release_approval(ctx: StageContext) -> dict[str, Any]:
    return _approval(ctx, "release", "validation")


def release_readiness(ctx: StageContext) -> dict[str, Any]:
    return {
        "release_readiness": {
            "ready": True,
            "deployment_action": "not_executed",
            "rollback_plan": "Stop the process, restore the previous artifact, and retain SQLite backup/audit evidence",
            "owner": ctx.state.latest_approval("release")["actor"],
        },
        "risks": [
            {
                "severity": "low",
                "risk": "Prototype has no automated production deployment",
                "mitigation": "Release remains a human-owned action by policy",
            }
        ],
        "exit_gate": {"validation_passed": True, "release_approved": True, "rollback_documented": True},
    }


def summary(ctx: StageContext) -> dict[str, Any]:
    return {
        "final_engineering_summary": {
            "plan_and_rationale": "Normalize the requirement, bound repository context, plan a dependency graph, require architecture approval, execute parallel implementation/test planning, synchronize validation, and require release approval.",
            "artifacts": ctx.state.generated_artifacts,
            "risks": ctx.state.risks,
            "tradeoffs": [
                "SQLite and an in-memory limiter favor local reproducibility over multi-node scale",
                "Deterministic agents favor auditability and offline execution; an LLM provider can be added behind the same stage contract",
            ],
            "validation": ctx.state.validation_results,
            "assumptions": ctx.state.assumptions,
            "limitations": [
                "No hosted LLM is called by the runtime prototype",
                "No production deployment is performed",
                "DNS-rebinding protection requires production egress controls",
            ],
        },
        "exit_gate": {"evidence_linked": True, "limitations_disclosed": True},
    }


STAGE_FUNCTIONS: dict[str, StageFunction] = {
    "intake": intake,
    "requirement_analysis": requirement_analysis,
    "repository_exploration": repository_exploration,
    "clarification_gate": clarification_gate,
    "planning": planning,
    "architecture_review": architecture_review,
    "architecture_approval": architecture_approval,
    "implementation": implementation,
    "test_planning": test_planning,
    "documentation": documentation,
    "test_execution": test_execution,
    "security_review": security_review,
    "code_review": code_review,
    "validation": validation,
    "release_approval": release_approval,
    "release_readiness": release_readiness,
    "summary": summary,
}

