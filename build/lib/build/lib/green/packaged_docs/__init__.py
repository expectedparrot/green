from __future__ import annotations

from importlib.resources import files


def load_meta() -> str:
    return _read_text("META.md")


def load_agent() -> str:
    return _read_text("AGENT.md")


def load_readme() -> str:
    return _read_text("README.md")


def _read_text(name: str) -> str:
    return files(__name__).joinpath(name).read_text(encoding="utf-8")
