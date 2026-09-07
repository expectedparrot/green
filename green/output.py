from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

import typer

from .errors import GreenError
from .cli_errors import invocation_argv


ENVELOPE_SCHEMA_VERSION = "1.0"


def should_emit_json(human_flag: bool) -> bool:
    if human_flag:
        return False
    return os.getenv("GREEN_HUMAN_OUTPUT", "").lower() != "true"


def make_payload(
    command: str,
    status: str,
    project_root: Path | None,
    data: dict | None = None,
    artifacts: dict | None = None,
    warnings: list | None = None,
    errors: list | None = None,
    next_steps: list | None = None,
) -> dict[str, Any]:
    return {
        "schema_version": ENVELOPE_SCHEMA_VERSION,
        "command": command,
        "argv": invocation_argv.get() if invocation_argv.get() is not None else sys.argv[1:],
        "status": status,
        "project_root": str(project_root) if project_root else None,
        "data": data or {},
        "artifacts": artifacts or {},
        "warnings": warnings or [],
        "errors": errors or [],
        "next_steps": next_steps or [],
    }


def emit_json(payload: dict) -> None:
    # The agent contract is exactly one compact JSON value on stdout. Progress
    # belongs on stderr and human rendering is opt-in with --human.
    typer.echo(json.dumps(payload, separators=(",", ":"), sort_keys=False))


def _human_fallback(command: str, data: dict | None, next_steps: list | None) -> str:
    lines = [f"ok: {command}"]
    if data:
        for key, value in data.items():
            if isinstance(value, (str, int, float, bool)) or value is None:
                lines.append(f"  {key}: {value}")
            elif isinstance(value, list):
                lines.append(f"  {key}: {len(value)} item(s)")
            elif isinstance(value, dict):
                lines.append(f"  {key}:")
                for k, v in list(value.items())[:8]:
                    if isinstance(v, (str, int, float, bool)) or v is None:
                        lines.append(f"    {k}: {v}")
                    else:
                        lines.append(f"    {k}: …")
                if len(value) > 8:
                    lines.append(f"    … {len(value) - 8} more")
    if next_steps:
        lines.append("next:")
        for step in next_steps[:3]:
            label = step.get("label") or step.get("reason") or ""
            cmd = step.get("command") or ""
            lines.append(f"  - {label}: {cmd}" if label else f"  - {cmd}")
    return "\n".join(lines)


def finish(
    command: str,
    project_root: Path | None,
    data: dict | None = None,
    artifacts: dict | None = None,
    warnings: list | None = None,
    next_steps: list | None = None,
    human: bool = False,
    human_text: str | None = None,
) -> None:
    if should_emit_json(human):
        emit_json(make_payload(command, "ok", project_root, data, artifacts, warnings, [], next_steps))
    elif human_text:
        typer.echo(human_text)
    else:
        typer.echo(_human_fallback(command, data, next_steps))


def fail(command: str, project_root: Path | None, error: Exception, human: bool = False) -> None:
    if isinstance(error, GreenError):
        err = {
            "code": error.code,
            "message": error.message,
            "context": error.context,
            "hint": error.hint,
        }
        exit_code = error.exit_code
    else:
        err = {
            "code": "INTERNAL_ERROR",
            "message": str(error),
            "context": {},
            "hint": "Run `green validate` or retry with `--human` for a concise diagnostic.",
        }
        exit_code = 5
    if should_emit_json(human):
        emit_json(make_payload(command, "error", project_root, errors=[err]))
    else:
        typer.echo(f"{err['code']}: {err['message']}", err=True)
        if err["hint"]:
            typer.echo(f"Hint: {err['hint']}", err=True)
    raise typer.Exit(exit_code)
