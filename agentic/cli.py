from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from agentic.graph import Orchestrator
from agentic.scenarios import scenario_names


def _orchestrator(args: argparse.Namespace) -> Orchestrator:
    return Orchestrator(workspace=Path(args.workspace), artifact_root=Path(args.output))


def _result(state: Any) -> dict[str, Any]:
    return {
        "workflow_id": state.workflow_id,
        "status": state.status,
        "current_stage": state.current_stage,
        "pending_approval": state.pending_approval,
        "retries": state.metrics["retry_count"],
        "replans": state.metrics["replanning_count"],
        "rollbacks": state.metrics["rollback_count"],
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Governed agentic SDLC workflow for the URL shortener"
    )
    parser.add_argument("--workspace", default=".", help="approved repository root")
    parser.add_argument("--output", default="artifacts", help="workflow state/trace directory")
    subparsers = parser.add_subparsers(dest="command", required=True)

    run = subparsers.add_parser("run", help="create and run a scenario until a gate")
    run.add_argument("--scenario", choices=scenario_names(), required=True)
    run.add_argument("--requirement", help="override the scenario requirement")

    resume = subparsers.add_parser("resume", help="resume a stored workflow")
    resume.add_argument("workflow_id")

    approve = subparsers.add_parser("approve", help="record a human approval or rejection")
    approve.add_argument("workflow_id")
    approve.add_argument("gate", choices=("clarification", "architecture", "release"))
    approve.add_argument("--actor", required=True)
    approve.add_argument("--reason", required=True)
    approve.add_argument("--reject", action="store_true")
    approve.add_argument("--resume", action="store_true", help="resume immediately after approval")

    revise = subparsers.add_parser("revise", help="change a requirement and invalidate descendants")
    revise.add_argument("workflow_id")
    revise.add_argument("--requirement", required=True)
    revise.add_argument("--resume", action="store_true")

    show = subparsers.add_parser("show", help="print a stored workflow state")
    show.add_argument("workflow_id")

    subparsers.add_parser("metrics", help="print aggregate reliability metrics")
    subparsers.add_parser("scenarios", help="list built-in scenarios")
    return parser


def main() -> None:
    args = build_parser().parse_args()
    orchestrator = _orchestrator(args)
    if args.command == "run":
        state = orchestrator.create(args.scenario, request=args.requirement)
        state = orchestrator.run(state)
        print(json.dumps(_result(state), indent=2, sort_keys=True))
        return
    if args.command == "resume":
        state = orchestrator.run(orchestrator.load(args.workflow_id))
        print(json.dumps(_result(state), indent=2, sort_keys=True))
        return
    if args.command == "approve":
        state = orchestrator.load(args.workflow_id)
        state = orchestrator.approve(
            state,
            args.gate,
            actor=args.actor,
            decision="rejected" if args.reject else "approved",
            reason=args.reason,
        )
        if args.resume and not args.reject:
            state = orchestrator.run(state)
        print(json.dumps(_result(state), indent=2, sort_keys=True))
        return
    if args.command == "revise":
        state = orchestrator.revise_requirement(
            orchestrator.load(args.workflow_id), args.requirement
        )
        if args.resume:
            state = orchestrator.run(state)
        print(json.dumps(_result(state), indent=2, sort_keys=True))
        return
    if args.command == "show":
        print(json.dumps(orchestrator.load(args.workflow_id).to_dict(), indent=2, sort_keys=True))
        return
    if args.command == "metrics":
        print(json.dumps(orchestrator.store.aggregate_metrics(), indent=2, sort_keys=True))
        return
    if args.command == "scenarios":
        print(json.dumps({"scenarios": scenario_names()}, indent=2))


if __name__ == "__main__":
    main()

