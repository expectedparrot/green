from __future__ import annotations

import hashlib
import fcntl
import json
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from contextlib import contextmanager

from .errors import AlreadyExists, InvalidInput, NoProject, NotFound, ValidationFailed


SUPPORTED_TYPES = {
    "generic-conjoint",
    "brand-specific-conjoint",
    "brand-price-tradeoff",
    "maxdiff",
    "gabor-granger",
    "van-westendorp",
    "kano",
    "turf",
}


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def read_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, sort_keys=True)
        f.write("\n")
    os.replace(tmp, path)


def canonical_json(data: Any) -> bytes:
    return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def sha256_bytes(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def file_hash(path: Path) -> str:
    return sha256_bytes(path.read_bytes())


def validate_name(name: str, kind: str = "name") -> str:
    if not isinstance(name, str) or not name.strip() or name in {".", ".."} or any(ch in name for ch in "/\\"):
        raise InvalidInput(f"Invalid {kind}: {name}", {kind: name}, "Use a simple name without path separators.")
    return name


def find_project(start: Path | None = None) -> Path | None:
    cur = (start or Path.cwd()).resolve()
    if cur.name == ".green" and cur.is_dir():
        return cur.parent
    for candidate in [cur, *cur.parents]:
        if (candidate / ".green" / "project.json").exists():
            return candidate
    return None


class Store:
    def __init__(self, root: Path):
        self.root = root.resolve()
        self.green = self.root / ".green"

    @classmethod
    def discover(cls, project_dir: Path | None = None, require: bool = True) -> "Store | None":
        if project_dir:
            root = project_dir.resolve()
            if (root / ".green").exists() or not require:
                return cls(root)
            raise NoProject(str(root))
        found = find_project()
        if found:
            return cls(found)
        if require:
            raise NoProject(str(Path.cwd()))
        return None

    def path(self, *parts: str) -> Path:
        return self.green.joinpath(*parts)

    def exists(self) -> bool:
        return self.path("project.json").exists()

    def init(self, study_type: str, description: str | None = None) -> dict:
        if study_type not in SUPPORTED_TYPES:
            raise InvalidInput(
                f"Unknown study type: {study_type}",
                {"study_type": study_type},
                f"Use one of: {', '.join(sorted(SUPPORTED_TYPES))}.",
            )
        if self.exists():
            raise AlreadyExists("project", str(self.root))
        for dirname in [
            "events",
            "events/.trash",
            "cache",
            "agents",
            "designs",
            "data",
            "models",
            "markets",
            "reports",
            "generated",
            "plans",
        ]:
            self.path(dirname).mkdir(parents=True, exist_ok=True)
        project = {
            "id": str(uuid.uuid4()),
            "study_type": study_type,
            "schema_version": 3,
            "created_at": utc_now(),
        }
        if description:
            project["description"] = description
        write_json(self.path("project.json"), project)
        init_payload = {"study_type": study_type}
        if description:
            init_payload["description"] = description
        self.append_event("green init", "project.initialized", init_payload)
        return project

    def project(self) -> dict:
        if not self.exists():
            raise NoProject(str(self.root))
        return read_json(self.path("project.json"))

    def event_files(self) -> list[Path]:
        return sorted(p for p in self.path("events").glob("*.json") if p.name[:8].isdigit())

    def read_events(self) -> list[dict]:
        return [read_json(path) for path in self.event_files()]

    def validate_event_chain(self) -> list[dict]:
        issues = []
        expected_parent_seq = 0
        expected_parent_hash = None
        for path in self.event_files():
            try:
                event = read_json(path)
            except json.JSONDecodeError as exc:
                issues.append({"code": "LOG_CORRUPT", "message": f"Event file is not valid JSON: {path.name}", "detail": str(exc)})
                continue
            seq = event.get("seq")
            if seq != expected_parent_seq + 1:
                issues.append({"code": "LOG_SEQUENCE_GAP", "message": f"Expected event seq {expected_parent_seq + 1}, found {seq}.", "path": str(path)})
            parent = event.get("parent") or {}
            if parent.get("seq") != expected_parent_seq or parent.get("hash") != expected_parent_hash:
                issues.append({
                    "code": "LOG_PARENT_MISMATCH",
                    "message": f"Event {seq} does not point to the expected parent.",
                    "expected": {"seq": expected_parent_seq, "hash": expected_parent_hash},
                    "observed": parent,
                    "path": str(path),
                })
            observed_hash = event.get("hash")
            event_for_hash = {key: value for key, value in event.items() if key != "hash"}
            expected_hash = sha256_bytes(canonical_json(event_for_hash))
            if observed_hash != expected_hash:
                issues.append({
                    "code": "LOG_HASH_MISMATCH",
                    "message": f"Event {seq} hash does not match event contents.",
                    "expected": expected_hash,
                    "observed": observed_hash,
                    "path": str(path),
                })
            expected_parent_seq = int(seq or expected_parent_seq + 1)
            expected_parent_hash = observed_hash
        return issues

    def head(self) -> tuple[int, str | None]:
        events = self.read_events()
        if not events:
            return 0, None
        last = events[-1]
        return int(last["seq"]), str(last["hash"])

    @contextmanager
    def locked(self):
        self.green.mkdir(parents=True, exist_ok=True)
        lock_path = self.path("lock")
        with lock_path.open("a", encoding="utf-8") as lock_file:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)

    def append_event(self, command: str, event_type: str, payload: dict) -> dict:
        with self.locked():
            if event_type == "model.estimated":
                state = self.state()
                payload = {**payload, "definition": {key: state[key] for key in ("dimensions", "interactions", "constraints", "reference_levels", "option_none")}}
            seq, parent_hash = self.head()
            next_seq = seq + 1
            event = {
                "seq": next_seq,
                "ts": utc_now(),
                "schema": 3,
                "command": command,
                "type": event_type,
                "payload": payload,
                "parent": {"seq": seq, "hash": parent_hash},
            }
            event["hash"] = sha256_bytes(canonical_json(event))
            write_json(self.path("events", f"{next_seq:08d}.json"), event)
            return event

    def state(self, until_seq: int | None = None) -> dict:
        project = self.project()
        state: dict[str, Any] = {
            "project": project,
            "dimensions": {},
            "item_lists": {},
            "product": None,
            "price_points": [],
            "features": {},
            "option_none": False,
            "prohibitions": {},
            "constraints": {},
            "interactions": {},
            "reference_levels": {},
            "designs": {},
            "generated": {},
            "fieldings": {},
            "plans": {},
            "agent_lists": {},
            "data": {},
            "models": {},
            "markets": {},
            "reports": {},
            "head_seq": 0,
            "head_hash": None,
        }
        for event in self.read_events():
            if until_seq is not None and int(event["seq"]) > until_seq:
                break
            self._apply(state, event)
            state["head_seq"] = event["seq"]
            state["head_hash"] = event["hash"]
        return state

    def event_by_seq(self, seq: int) -> dict:
        for event in self.read_events():
            if int(event["seq"]) == seq:
                return event
        raise NotFound("event", f"seq:{seq}")

    def producing_event_for_path(self, path: Path) -> dict:
        target = path.resolve()
        for event in reversed(self.read_events()):
            payload = event.get("payload", {})
            rel_path = payload.get("path")
            if not rel_path:
                continue
            artifact_root = (self.root / rel_path).resolve()
            try:
                target.relative_to(artifact_root)
            except ValueError:
                continue
            return event
        raise NotFound("artifact provenance", str(path))

    def _apply(self, state: dict, event: dict) -> None:
        payload = event["payload"]
        typ = event["type"]
        if typ == "dimension.added":
            name = payload["name"]
            state["dimensions"][name] = {**payload, "levels": []}
        elif typ == "dimension.role.set":
            state["dimensions"][payload["name"]].update(role=payload["role"], unit=payload.get("unit"))
        elif typ == "analysis.verified":
            state["verification"] = payload
        elif typ == "study.defined":
            state.update(payload["definition"])
        elif typ == "product.described":
            state["product"] = payload
        elif typ == "price-point.added":
            if payload["price"] not in state["price_points"]:
                state["price_points"].append(payload["price"])
                state["price_points"].sort()
        elif typ == "price-point.removed":
            if payload["price"] in state["price_points"]:
                state["price_points"].remove(payload["price"])
        elif typ == "feature.added":
            state["features"][payload["id"]] = payload
        elif typ == "feature.removed":
            state["features"].pop(payload["id"], None)
        elif typ == "item.added":
            item_list = state["item_lists"].setdefault(payload["list"], {})
            item_list[payload["item"]] = {"id": payload["item"], "label": payload.get("label") or payload["item"], "attributes": payload.get("attributes") or {}}
        elif typ == "item.removed":
            state["item_lists"].get(payload["list"], {}).pop(payload["item"], None)
        elif typ == "dimension.removed":
            state["dimensions"].pop(payload["name"], None)
        elif typ == "dimension.ordered.set":
            dim = state["dimensions"].get(payload["name"])
            if dim is not None:
                dim["ordered"] = bool(payload["ordered"])
        elif typ == "dimension.labeled":
            dim = state["dimensions"].get(payload["name"])
            if dim is not None:
                dim["label"] = payload["label"]
        elif typ == "level.labeled":
            dim = state["dimensions"].get(payload["dimension"])
            if dim is not None:
                labels = dim.setdefault("level_labels", {})
                labels[str(payload["level"])] = payload["label"]
        elif typ == "level.added":
            dim = state["dimensions"].setdefault(payload["dimension"], {"levels": []})
            if payload["level"] not in dim["levels"]:
                dim["levels"].append(payload["level"])
        elif typ == "level.removed":
            dim = state["dimensions"].get(payload["dimension"])
            if dim and payload["level"] in dim.get("levels", []):
                dim["levels"].remove(payload["level"])
        elif typ == "level.renamed":
            dim = state["dimensions"].get(payload["dimension"])
            levels = dim.get("levels", []) if dim else []
            if payload["from"] in levels:
                levels[levels.index(payload["from"])] = payload["to"]
        elif typ == "option.none.set":
            state["option_none"] = bool(payload["enabled"])
        elif typ == "prohibition.added":
            state["prohibitions"][payload["id"]] = payload
        elif typ == "prohibition.removed":
            state["prohibitions"].pop(payload["id"], None)
        elif typ == "constraint.added":
            state["constraints"][payload["dimension"]] = payload
        elif typ == "constraint.removed":
            state["constraints"].pop(payload["dimension"], None)
        elif typ == "interaction.added":
            key = ":".join(sorted(payload["dimensions"]))
            state["interactions"][key] = {"dimensions": sorted(payload["dimensions"])}
        elif typ == "interaction.removed":
            key = ":".join(sorted(payload["dimensions"]))
            state["interactions"].pop(key, None)
        elif typ == "reference-levels.set":
            state["reference_levels"][payload["dimension"]] = payload["values"]
        elif typ == "design.generated":
            state["designs"][payload["name"]] = payload
        elif typ == "code.generated":
            state["generated"][payload["name"]] = payload
        elif typ == "fielding.registered":
            state["fieldings"][payload["job_name"]] = payload
        elif typ == "plan.created":
            state["plans"][payload["name"]] = payload
        elif typ == "agent-list.created":
            state["agent_lists"][payload["name"]] = {"name": payload["name"], "agents": {}}
        elif typ == "agent-list.cloned":
            state["agent_lists"][payload["to"]] = {"name": payload["to"], "agents": dict(payload.get("agents", {}))}
        elif typ == "agent-list.deleted":
            state["agent_lists"].pop(payload["name"], None)
        elif typ == "agent.added":
            agent_list = state["agent_lists"].setdefault(payload["list"], {"name": payload["list"], "agents": {}})
            traits = dict(payload.get("traits") or {})
            traits.pop("persona", None)
            short_id = payload.get("id") or payload["persona"]
            agent_list["agents"][payload["persona"]] = {"id": short_id, "traits": traits}
        elif typ == "agent.removed":
            agent_list = state["agent_lists"].get(payload["list"])
            if agent_list:
                agent_list["agents"].pop(payload["persona"], None)
        elif typ in {"data.imported", "data.simulated"}:
            state["data"][payload["name"]] = payload
        elif typ == "model.estimated":
            state["models"][payload["name"]] = payload
        elif typ == "market.created":
            state["markets"][payload["name"]] = {"name": payload["name"], "products": {}}
        elif typ == "market.cloned":
            state["markets"][payload["to"]] = {"name": payload["to"], "products": dict(payload.get("products", {}))}
        elif typ == "market.deleted":
            state["markets"].pop(payload["name"], None)
        elif typ == "market.product.added":
            market = state["markets"].setdefault(payload["market"], {"name": payload["market"], "products": {}})
            market["products"][payload["product"]] = payload["values"]
        elif typ == "market.product.updated":
            market = state["markets"].setdefault(payload["market"], {"name": payload["market"], "products": {}})
            current = market["products"].setdefault(payload["product"], {})
            current.update(payload["values"])
        elif typ == "market.product.removed":
            market = state["markets"].get(payload["market"])
            if market:
                market["products"].pop(payload["product"], None)
        elif typ == "report.generated":
            state["reports"][payload["name"]] = payload
        elif typ == "artifact.deleted":
            collections = {"design": "designs", "data": "data", "model": "models", "report": "reports", "generated": "generated", "plan": "plans"}
            collection = collections.get(payload["kind"], payload["kind"] + "s")
            state.get(collection, {}).pop(payload["name"], None)

    def require_dimension(self, name: str) -> dict:
        state = self.state()
        try:
            return state["dimensions"][name]
        except KeyError as exc:
            raise NotFound("dimension", name) from exc

    def require_design(self, name: str) -> dict:
        state = self.state()
        if name not in state["designs"]:
            raise NotFound("design", name)
        return state["designs"][name]

    def validate_generic_conjoint_definition(self) -> list[dict]:
        state = self.state()
        issues = []
        if state["project"]["study_type"] != "generic-conjoint":
            issues.append({"code": "UNIMPLEMENTED_STUDY_TYPE", "message": "This milestone implements generic-conjoint only."})
        if not state["dimensions"]:
            issues.append({"code": "NO_DIMENSIONS", "message": "Add at least one dimension."})
        for name, dim in state["dimensions"].items():
            if dim.get("type") == "categorical" and len(dim.get("levels", [])) < 2:
                issues.append({"code": "TOO_FEW_LEVELS", "message": f"Dimension '{name}' needs at least two levels."})
        return issues

    def validate_definition(self) -> list[dict]:
        if self.project()["study_type"] == "generic-conjoint":
            return self.validate_generic_conjoint_definition()
        if self.project()["study_type"] == "maxdiff":
            state = self.state()
            items = state.get("item_lists", {})
            total = sum(len(values) for values in items.values())
            issues = []
            if len(items) != 1:
                issues.append({"code": "MAXDIFF_ITEM_LIST_COUNT", "message": "MaxDiff requires exactly one item list."})
            if total < 4:
                issues.append({"code": "MAXDIFF_TOO_FEW_ITEMS", "message": "MaxDiff requires at least four items."})
            return issues
        if self.project()["study_type"] == "gabor-granger":
            state = self.state(); issues = []
            if not state.get("product"):
                issues.append({"code": "PRODUCT_MISSING", "message": "Describe the product."})
            if len(state.get("price_points", [])) < 2:
                issues.append({"code": "PRICE_POINTS_TOO_FEW", "message": "Gabor-Granger requires at least two price points."})
            return issues
        if self.project()["study_type"] == "van-westendorp":
            return [] if self.state().get("product") else [{"code": "PRODUCT_MISSING", "message": "Describe the product."}]
        if self.project()["study_type"] == "kano":
            state = self.state(); issues = []
            if not state.get("product"):
                issues.append({"code": "PRODUCT_MISSING", "message": "Describe the product whose features respondents will evaluate."})
            if not state.get("features"):
                issues.append({"code": "FEATURES_MISSING", "message": "Add at least one feature."})
            return issues
        if self.project()["study_type"] == "turf":
            items = self.state().get("item_lists", {})
            return [] if sum(len(values) for values in items.values()) >= 2 else [{"code": "TURF_TOO_FEW_ITEMS", "message": "TURF requires at least two items."}]
        return [{"code": "UNIMPLEMENTED_STUDY_TYPE", "message": f"Study type `{self.project()['study_type']}` is not implemented."}]

    def ensure_definition_ready(self) -> None:
        issues = self.validate_definition()
        if issues:
            raise ValidationFailed(
                "Study definition is incomplete.",
                {"issues": issues},
                "Add dimensions and levels, then run `green validate`.",
            )
