from __future__ import annotations

import re
from importlib import resources

DOCS: dict[str, dict] = {
    "manual": {"title": "Executable Conjoint Manual", "summary": "Build the LaTeX robot-housekeeper textbook and reproducible offline example.", "file": "manual.md"},
    "statistical-methods": {"title": "Statistical Methods", "summary": "Full HB, MAP, respondent simulation, RFC and joint uncertainty propagation.", "file": "statistical-methods.md"},
    "study-spec": {"title": "Study Specifications", "summary": "Validate and import complete YAML/JSON studies.", "file": "study-spec.md"},
    "overview": {"title": "Overview", "summary": "What green does and does not do.", "file": "overview.md"},
    "getting-started": {"title": "Getting Started", "summary": "First generic conjoint workflow.", "file": "getting-started.md"},
    "workflow": {"title": "Workflow", "summary": "Phases, approval gates, and next commands.", "file": "workflow.md"},
    "study-types": {"title": "Study Types", "summary": "Supported study types and current milestone scope.", "file": "study-types.md"},
    "maxdiff": {"title": "MaxDiff", "summary": "Items, balanced sets, native fielding, pooled utilities, and rankings.", "file": "maxdiff.md"},
    "codegen": {"title": "Expected Parrot Fielding", "summary": "Native `.ep` packages, manifests, Humanize, plans, and Results registration.", "file": "codegen.md"},
    "schemas": {"title": "Schemas", "summary": "Event, design, and response artifact schemas.", "file": "schemas.md"},
    "troubleshooting": {"title": "Troubleshooting", "summary": "Error codes and recovery hints.", "file": "troubleshooting.md"},
}


def load_doc(topic: str) -> str:
    meta = DOCS[topic]
    base = resources.files("green").joinpath("docs_content")
    return base.joinpath(meta["file"]).read_text(encoding="utf-8")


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
