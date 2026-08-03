from __future__ import annotations

import json
import re
import subprocess
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any


class PolicyViolation(RuntimeError):
    pass


SECRET_KEY_PATTERN = re.compile(r"(?i)(api[_-]?key|token|password|secret|credential)")
SECRET_VALUE_PATTERN = re.compile(
    r"(?i)(bearer\s+[A-Za-z0-9._-]{8,}|(api[_-]?key|token|password|secret)\s*[:=]\s*\S+)"
)


def redact(value: Any, *, key: str = "") -> Any:
    if SECRET_KEY_PATTERN.search(key):
        return "[REDACTED]"
    if isinstance(value, dict):
        return {name: redact(item, key=name) for name, item in value.items()}
    if isinstance(value, list):
        return [redact(item) for item in value]
    if isinstance(value, str):
        return SECRET_VALUE_PATTERN.sub("[REDACTED]", value)
    return value


class PolicyEngine:
    ALLOWED_PREFIXES = (
        ("python3", "-m", "unittest"),
        ("python3", "-m", "compileall"),
        ("rg",),
    )
    FORBIDDEN_FRAGMENTS = (
        "rm -rf",
        "sudo ",
        "kubectl ",
        "terraform apply",
        "drop table",
        "delete from",
        "curl ",
        "wget ",
        "git push",
        "git commit",
    )

    def __init__(
        self,
        *,
        max_timeout_seconds: float = 30.0,
        max_output_chars: int = 50_000,
        max_generated_files: int = 50,
    ):
        self.max_timeout_seconds = max_timeout_seconds
        self.max_output_chars = max_output_chars
        self.max_generated_files = max_generated_files

    def check_command(self, args: list[str], timeout_seconds: float) -> None:
        if not args:
            raise PolicyViolation("empty commands are not allowed")
        joined = " ".join(args).lower()
        if any(fragment in joined for fragment in self.FORBIDDEN_FRAGMENTS):
            raise PolicyViolation("command blocked by destructive or external-action policy")
        if any(token in joined for token in (";", "&&", "||", "`", "$(")):
            raise PolicyViolation("shell control operators are not allowed")
        if not any(tuple(args[: len(prefix)]) == prefix for prefix in self.ALLOWED_PREFIXES):
            raise PolicyViolation(f"tool is not allowlisted: {args[0]}")
        if timeout_seconds <= 0 or timeout_seconds > self.max_timeout_seconds:
            raise PolicyViolation("tool timeout exceeds the configured policy boundary")

    def check_stage_output(self, output: dict[str, Any]) -> None:
        encoded = json.dumps(output, default=str)
        if len(encoded) > self.max_output_chars:
            raise PolicyViolation("stage output exceeds the context/output budget")
        if len(output.get("generated_artifacts", [])) > self.max_generated_files:
            raise PolicyViolation("stage generated too many files")


@dataclass(slots=True)
class ToolCall:
    tool: str
    arguments: list[str]
    status: str
    exit_code: int | None
    duration_ms: float
    stdout: str
    stderr: str
    timeout_seconds: float

    def to_dict(self) -> dict[str, Any]:
        return redact(asdict(self))


class ToolRunner:
    def __init__(self, policy: PolicyEngine, workspace: Path):
        self.policy = policy
        self.workspace = workspace.resolve()

    def run(
        self,
        args: list[str],
        *,
        timeout_seconds: float = 20.0,
        cwd: Path | None = None,
    ) -> ToolCall:
        self.policy.check_command(args, timeout_seconds)
        selected_cwd = (cwd or self.workspace).resolve()
        if selected_cwd != self.workspace and self.workspace not in selected_cwd.parents:
            raise PolicyViolation("tool working directory escapes the approved workspace")
        started = time.monotonic()
        try:
            result = subprocess.run(
                args,
                cwd=selected_cwd,
                check=False,
                capture_output=True,
                text=True,
                timeout=timeout_seconds,
                shell=False,
            )
            return ToolCall(
                tool=args[0],
                arguments=args[1:],
                status="SUCCEEDED" if result.returncode == 0 else "FAILED",
                exit_code=result.returncode,
                duration_ms=round((time.monotonic() - started) * 1000, 3),
                stdout=result.stdout[-4_000:],
                stderr=result.stderr[-4_000:],
                timeout_seconds=timeout_seconds,
            )
        except subprocess.TimeoutExpired as exc:
            stdout = exc.stdout.decode() if isinstance(exc.stdout, bytes) else (exc.stdout or "")
            stderr = exc.stderr.decode() if isinstance(exc.stderr, bytes) else (exc.stderr or "")
            return ToolCall(
                tool=args[0],
                arguments=args[1:],
                status="TIMED_OUT",
                exit_code=None,
                duration_ms=round((time.monotonic() - started) * 1000, 3),
                stdout=stdout[-4_000:],
                stderr=stderr[-4_000:],
                timeout_seconds=timeout_seconds,
            )

