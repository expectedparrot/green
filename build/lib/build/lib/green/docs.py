from __future__ import annotations

import hashlib
import re
from importlib import resources

from .packaged_docs import load_agent, load_readme

STARTUP_DOCS: dict[str, dict] = {
    "agent": {"name": "AGENT.md", "file": "AGENT.md"},
    "readme": {"name": "README.md", "file": "README.md"},
}

DOCS: dict[str, dict] = {
    "overview": {"title": "Overview", "summary": "What green does and does not do.", "file": "overview.md"},
    "getting-started": {"title": "Getting Started", "summary": "First generic conjoint workflow.", "file": "getting-started.md"},
    "workflow": {"title": "Workflow", "summary": "Phases, approval gates, and next commands.", "file": "workflow.md"},
    "study-types": {"title": "Study Types", "summary": "Supported study types and current milestone scope.", "file": "study-types.md"},
    "codegen": {"title": "Code Generation", "summary": "Generated EDSL files, manifests, plans, and import flow.", "file": "codegen.md"},
    "schemas": {"title": "Schemas", "summary": "Event, design, and response artifact schemas.", "file": "schemas.md"},
    "troubleshooting": {"title": "Troubleshooting", "summary": "Error codes and recovery hints.", "file": "troubleshooting.md"},
}


def load_doc(topic: str) -> str:
    meta = DOCS[topic]
    base = resources.files("green").joinpath("docs_content")
    return base.joinpath(meta["file"]).read_text(encoding="utf-8")


def load_startup_doc(name: str) -> str:
    if name == "agent":
        return load_agent()
    if name == "readme":
        return load_readme()
    raise KeyError(name)


def startup_docs_payload() -> dict[str, dict[str, str]]:
    payload = {}
    for key, meta in STARTUP_DOCS.items():
        markdown = load_startup_doc(key)
        payload[key] = {
            "name": meta["name"],
            "markdown": markdown,
            "sha256": hashlib.sha256(markdown.encode("utf-8")).hexdigest(),
        }
    return payload


def search_docs(query: str) -> list[dict]:
    terms = re.findall(r"[A-Za-z0-9_-]+", query.lower())
    if not terms:
        return []
    matches = []
    for topic, meta in DOCS.items():
        text = load_doc(topic)
        haystack = f"{topic} {meta['title']} {meta['summary']} {text}".lower()
        score = sum(haystack.count(term) for term in terms)
        if score == 0:
            continue
        snippet = ""
        for term in terms:
            idx = haystack.find(term)
            if idx >= 0:
                snippet = text[max(0, idx - 80): idx + 200].strip()
                break
        matches.append({**meta, "topic": topic, "score": score, "snippet": snippet})
    return sorted(matches, key=lambda item: item["score"], reverse=True)
