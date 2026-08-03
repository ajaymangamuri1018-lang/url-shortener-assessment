from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from agentic.graph import Orchestrator
from agentic.policies import PolicyEngine, PolicyViolation, ToolRunner
from agentic.scenarios import get_scenario


class OrchestrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.workspace = Path(__file__).resolve().parents[1]
        self.orchestrator = Orchestrator(
            workspace=self.workspace,
            artifact_root=Path(self.temporary.name) / "artifacts",
        )

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def _approve_and_finish(self, state):
        seen = []
        while state.status not in {"SUCCEEDED", "FAILED", "ROLLED_BACK", "SAFE_STOPPED"}:
            state = self.orchestrator.run(state)
            if state.status in {"WAITING_FOR_APPROVAL", "NEEDS_CLARIFICATION"}:
                gate = state.pending_approval["gate"]
                seen.append(gate)
                state = self.orchestrator.approve(
                    state,
                    gate,
                    actor="test-reviewer",
                    reason="Test reviewer verified the referenced evidence",
                )
        return state, seen

    def test_greenfield_is_resumable_and_requires_two_human_gates(self) -> None:
        state, gates = self._approve_and_finish(self.orchestrator.create("greenfield"))
        self.assertEqual(state.status, "SUCCEEDED")
        self.assertEqual(gates, ["architecture", "release"])
        directory = self.orchestrator.store.workflow_dir(state.workflow_id)
        self.assertTrue((directory / "audit.jsonl").is_file())
        self.assertTrue((directory / "final-summary.json").is_file())
        self.assertGreater(state.metrics["tool_call_count"], 0)

    def test_brownfield_retries_replans_and_selects_impacted_files(self) -> None:
        state, gates = self._approve_and_finish(self.orchestrator.create("brownfield"))
        self.assertEqual(state.status, "SUCCEEDED")
        self.assertEqual(gates, ["architecture", "release"])
        self.assertGreaterEqual(state.metrics["retry_count"], 1)
        self.assertEqual(state.metrics["replanning_count"], 1)
        self.assertTrue(any(item["path"].startswith("app/") for item in state.selected_files))
        self.assertTrue(state.stale_artifact_ids)

    def test_ambiguous_requirement_stops_before_planning_and_code(self) -> None:
        state = self.orchestrator.run(self.orchestrator.create("ambiguous"))
        self.assertEqual(state.status, "NEEDS_CLARIFICATION")
        self.assertEqual(state.pending_approval["gate"], "clarification")
        self.assertEqual(state.stage_records["implementation"].status, "PENDING")
        self.assertTrue(state.open_questions)

    def test_fallback_is_bounded_and_cannot_skip_architecture_approval(self) -> None:
        config = get_scenario("greenfield")
        config["simulate"]["transient_failures"] = {"architecture_review": 99}
        state = self.orchestrator.run(
            self.orchestrator.create("greenfield", scenario_config=config)
        )
        self.assertEqual(state.status, "WAITING_FOR_APPROVAL")
        self.assertTrue(state.stage_records["architecture_review"].fallback_used)
        self.assertEqual(state.metrics["retry_count"], 2)

    def test_permanent_validation_failure_rolls_back_sandbox_artifact(self) -> None:
        config = get_scenario("greenfield")
        config["simulate"]["permanent_failure_stage"] = "validation"
        state = self.orchestrator.run(
            self.orchestrator.create("greenfield", scenario_config=config)
        )
        state = self.orchestrator.approve(
            state,
            "architecture",
            actor="test-reviewer",
            reason="Architecture reviewed for rollback test",
        )
        state = self.orchestrator.run(state)
        self.assertEqual(state.status, "ROLLED_BACK")
        self.assertEqual(state.metrics["rollback_count"], 1)
        self.assertTrue(state.rollback_paths)

    def test_policy_violation_safe_stops_without_retry(self) -> None:
        config = get_scenario("greenfield")
        config["simulate"]["unsafe_command"] = True
        state = self.orchestrator.run(
            self.orchestrator.create("greenfield", scenario_config=config)
        )
        state = self.orchestrator.approve(
            state,
            "architecture",
            actor="security-reviewer",
            reason="Approve architecture but not unsafe commands",
        )
        state = self.orchestrator.run(state)
        self.assertEqual(state.status, "SAFE_STOPPED")
        self.assertEqual(state.metrics["retry_count"], 0)

    def test_human_rejection_safe_stops(self) -> None:
        state = self.orchestrator.run(self.orchestrator.create("greenfield"))
        state = self.orchestrator.approve(
            state,
            "architecture",
            actor="architecture-owner",
            decision="rejected",
            reason="Migration impact needs revision",
        )
        self.assertEqual(state.status, "SAFE_STOPPED")

    def test_requirement_revision_marks_downstream_evidence_stale(self) -> None:
        state, _ = self._approve_and_finish(self.orchestrator.create("greenfield"))
        old_summary = state.stage_records["summary"].output_artifact_id
        state = self.orchestrator.revise_requirement(
            state, "Build a URL shortener and retain analytics for 30 days"
        )
        self.assertEqual(state.requirement_version, 2)
        self.assertIn(old_summary, state.stale_artifact_ids)
        self.assertEqual(state.stage_records["intake"].status, "PENDING")
        self.assertIsNone(state.latest_approval("architecture"))
        self.assertEqual(state.validation_results, [])

    def test_retry_exhaustion_fails_before_implementation(self) -> None:
        config = get_scenario("greenfield")
        config["simulate"]["transient_failures"] = {"repository_exploration": 99}
        state = self.orchestrator.run(
            self.orchestrator.create("greenfield", scenario_config=config)
        )
        self.assertEqual(state.status, "FAILED")
        self.assertEqual(state.metrics["retry_count"], 2)
        self.assertEqual(state.stage_records["implementation"].status, "PENDING")

    def test_missing_repository_is_reported_with_bounded_context(self) -> None:
        empty_workspace = Path(self.temporary.name) / "empty-workspace"
        empty_workspace.mkdir()
        orchestrator = Orchestrator(
            workspace=empty_workspace,
            artifact_root=Path(self.temporary.name) / "empty-artifacts",
        )
        state = orchestrator.run(orchestrator.create("brownfield"))
        self.assertEqual(state.status, "WAITING_FOR_APPROVAL")
        self.assertEqual(state.selected_files, [])
        self.assertTrue(any("No relevant repository files" in risk["risk"] for risk in state.risks))

    def test_tool_timeout_and_command_policy(self) -> None:
        policy = PolicyEngine(max_timeout_seconds=1)
        runner = ToolRunner(policy, self.workspace)
        call = runner.run(
            ["python3", "-m", "unittest", "tests.slow_fixture"],
            timeout_seconds=0.01,
        )
        self.assertEqual(call.status, "TIMED_OUT")
        with self.assertRaises(PolicyViolation):
            policy.check_command(["rm", "-rf", "/"], 1)


if __name__ == "__main__":
    unittest.main()
