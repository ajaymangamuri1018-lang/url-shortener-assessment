from __future__ import annotations

from typing import Protocol

from agentic.stages import STAGE_FUNCTIONS, StageContext


class AgentProvider(Protocol):
    """Extension point for deterministic, local-model, or hosted-model stage agents."""

    name: str
    uses_model: bool

    def execute(self, stage: str, context: StageContext) -> dict[str, object]: ...


class DeterministicAgentProvider:
    """Default offline provider used for repeatable assessment execution."""

    name = "deterministic-offline"
    uses_model = False

    def execute(self, stage: str, context: StageContext) -> dict[str, object]:
        return STAGE_FUNCTIONS[stage](context)

