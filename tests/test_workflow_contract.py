from copy import deepcopy
import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from green.cli import app
from green.store import Store
from green.study_spec import EXAMPLE

runner = CliRunner()
ROOT = Path(__file__).resolve().parents[1]


def run(project, *args):
    result = runner.invoke(app, ["--project-dir", str(project), *args])
    assert result.exit_code == 0, result.output
    return json.loads(result.stdout)


def specification(kind):
    spec = {
        "schema_version": "1.0",
        "study_type": kind,
        "description": "Offline contract fixture",
        "agent_lists": {"panel": [{"id": "r001", "persona": "Fixture respondent"}]},
    }
    if kind == "generic-conjoint":
        spec["dimensions"] = [
            {"name": "brand", "type": "categorical", "levels": ["A", "B", "C"]}
        ]
        spec["option_none"] = True
    if kind in {"maxdiff", "turf"}:
        spec["item_lists"] = {"items": ["a", "b", "c", "d"]}
    if kind in {"gabor-granger", "van-westendorp", "kano"}:
        spec["product"] = {
            "name": "product",
            "description": "Fixture product",
            "unit": "USD",
        }
    if kind == "gabor-granger":
        spec["price_points"] = [10, 20, 30, 40]
    if kind == "kano":
        spec["features"] = [{"id": "offline", "label": "Offline support"}]
    return spec


def import_spec(tmp_path, kind="generic-conjoint"):
    source = tmp_path / "spec.json"
    source.write_text(json.dumps(specification(kind)))
    project = tmp_path / "study with spaces"
    run(project, "study", "import", str(source))
    return project


@pytest.mark.parametrize(
    "kind",
    ["generic-conjoint", "maxdiff", "gabor-granger", "van-westendorp", "kano", "turf"],
)
def test_next_runs_to_verified_completion_for_every_study_type(
    tmp_path, monkeypatch, kind
):
    project = import_spec(tmp_path, kind)
    monkeypatch.chdir(project)
    observed = set()
    for _ in range(15):
        status = run(project, "next")["data"]
        if status["phase"] == "complete":
            assert status["action"] is None
            break
        action = status["action"]
        signature = tuple(action["argv"])
        assert signature not in observed, (status["phase"], action)
        observed.add(signature)
        if action["may_spend_money"]:
            assert action["requires_user_approval"] and action["argv"][:2] == [
                "ep",
                "run",
            ]
            # Supply offline responses at the paid execution boundary.
            if kind in {"generic-conjoint", "maxdiff"}:
                run(
                    project,
                    "simulate",
                    "stub",
                    "--design",
                    "main",
                    "--name",
                    "responses",
                    "--seed",
                    "39",
                    "--respondents",
                    "30",
                )
            else:
                command = {
                    "gabor-granger": "import-gg",
                    "van-westendorp": "import-vw",
                    "kano": "import-kano",
                    "turf": "import-turf",
                }[kind]
                run(
                    project,
                    "data",
                    command,
                    str(ROOT / "examples" / kind / "responses.csv"),
                    "--name",
                    "responses",
                )
        else:
            result = runner.invoke(app, action["argv"][1:])
            assert result.exit_code == 0, result.output
    else:
        pytest.fail("Workflow failed to reach completion")
    inventory = run(project, "report", "list")["data"]
    assert inventory["valid"] and not inventory["missing"]


def test_new_dataset_requires_new_estimate_and_reports(tmp_path):
    project = import_spec(tmp_path)
    run(project, "design", "generate", "--name", "main", "--seed", "42")
    for name in ("first", "second"):
        run(
            project,
            "simulate",
            "stub",
            "--design",
            "main",
            "--name",
            name,
            "--seed",
            "9",
            "--respondents",
            "50",
        )
        run(project, "data", "quality", name)
        step = run(project, "next")["data"]
        assert step["phase"] == "data-ready"
        assert name in step["action"]["argv"]
        for _ in range(4):
            action = run(project, "next")["data"]["action"]
            result = runner.invoke(app, action["argv"][1:])
            assert result.exit_code == 0, result.output
        assert run(project, "next")["data"]["phase"] == "complete"
    assert len(Store(project).state()["models"]) == 2


def test_unrelated_plan_does_not_authorize_new_job_guidance(tmp_path, monkeypatch):
    project = import_spec(tmp_path)
    monkeypatch.chdir(project)
    run(project, "design", "generate", "--name", "main", "--seed", "42")
    run(project, "plan", "field", "--design", "main")  # draft only
    run(project, "field", "build", "--design", "main", "--job-name", "first")
    assert run(project, "next")["data"]["action"]["argv"][3:5] == ["plan", "field"]
    run(project, "plan", "field", "--design", "main", "--job-name", "first")
    run(
        project,
        "field",
        "build",
        "--design",
        "main",
        "--job-name",
        "second",
        "--output-dir",
        "second outputs",
    )
    action = run(project, "next")["data"]["action"]
    assert action["argv"][3:5] == ["plan", "field"]
    assert not action["may_spend_money"]
    run(project, "plan", "field", "--design", "main", "--job-name", "second")
    assert "second outputs/jobs.ep" in run(project, "next")["data"]["action"]["argv"]


def test_new_design_supersedes_existing_generated_job(tmp_path, monkeypatch):
    project = import_spec(tmp_path)
    monkeypatch.chdir(project)
    run(project, "design", "generate", "--name", "main", "--seed", "42")
    run(project, "field", "build", "--design", "main")
    run(project, "design", "generate", "--name", "redesign", "--seed", "43")
    status = run(project, "next")["data"]
    assert status["phase"] == "fielding-ready"
    assert "redesign" in status["action"]["argv"]


def test_price_role_is_explicit_and_model_definition_is_immutable(tmp_path):
    project = import_spec(tmp_path)
    run(
        project,
        "dimension",
        "add",
        "battery_hours",
        "--type",
        "continuous",
        "--range",
        "2:10",
    )
    from green.cli import infer_price_dimension
    from green.errors import ValidationFailed
    from green.workflow import required_report_kinds

    with pytest.raises(ValidationFailed, match="explicitly"):
        infer_price_dimension(Store(project).state()["dimensions"], None)
    assert "wtp" not in required_report_kinds(Store(project).state())
    run(
        project,
        "dimension",
        "add",
        "monthly_price",
        "--type",
        "continuous",
        "--range",
        "10:50",
        "--role",
        "price",
        "--unit",
        "USD",
    )
    run(project, "design", "generate", "--name", "main", "--seed", "42")
    run(
        project,
        "simulate",
        "stub",
        "--design",
        "main",
        "--name",
        "responses",
        "--seed",
        "42",
    )
    run(project, "estimate", "mnl", "--data", "responses", "--name", "model")
    run(
        project,
        "dimension",
        "set-role",
        "monthly_price",
        "--role",
        "attribute",
        "--unit",
        "EUR",
    )
    definition = Store(project).state()["models"]["model"]["definition"]
    assert definition["dimensions"]["monthly_price"]["unit"] == "USD"
    assert "wtp" in required_report_kinds(Store(project).state())


def test_spec_validation_and_dry_run_never_create_project(tmp_path):
    project = tmp_path / "study"
    source = tmp_path / "spec.json"
    source.write_text(json.dumps(EXAMPLE))
    run(project, "study", "validate", str(source))
    run(project, "study", "import", str(source), "--dry-run")
    assert not project.exists()
    bad = deepcopy(EXAMPLE)
    bad["dimensions"][0]["levels"] = ["A", "A"]
    source.write_text(json.dumps(bad))
    result = runner.invoke(
        app, ["--project-dir", str(project), "study", "import", str(source)]
    )
    assert result.exit_code != 0 and not project.exists()


@pytest.mark.parametrize(
    "args",
    [
        ["unknown"],
        ["dimension", "add"],
        ["dimension", "add", "price", "--type", "continuous", "--min", "10"],
        ["--config", "missing-config.yaml", "status"],
    ],
)
def test_parser_failures_have_one_json_envelope(args):
    result = runner.invoke(app, args)
    assert result.exit_code != 0
    envelope = json.loads(result.stdout)
    assert envelope["status"] == "error"
    assert envelope["argv"] == args
    assert envelope["errors"][0]["code"] == "CLI_USAGE_ERROR"
    assert not result.stderr


def test_human_parser_errors_and_doctor():
    result = runner.invoke(app, ["--human", "unknown"])
    assert result.exit_code != 0 and "Error" in result.stderr
    doctor = json.loads(runner.invoke(app, ["doctor"]).stdout)["data"]
    assert doctor["capabilities"]["json_errors"]
    assert Path(doctor["package_path"]).is_dir()
