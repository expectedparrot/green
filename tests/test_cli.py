from __future__ import annotations

import json
import py_compile
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from green.analysis import simulate_market
from green.cli import app
from green.schemas import read_table_payload, stable_columns_for


runner = CliRunner()


def payload(result):
    assert result.exit_code == 0, result.output
    return json.loads(result.output)


def write_results_ep(path: Path, answers_by_agent: dict[str, dict], traits_by_agent: dict[str, dict] | None = None) -> None:
    from edsl import Agent, Model, Results, Scenario, Survey
    from edsl.results import Result

    rows = [
        Result(
            agent=Agent(name=agent_id, traits={"green_respondent_id": agent_id, **(traits_by_agent or {}).get(agent_id, {})}),
            scenario=Scenario({}),
            model=Model("test"),
            iteration=0,
            answer=answers,
        )
        for agent_id, answers in answers_by_agent.items()
    ]
    Results(survey=Survey([]), data=rows).git.save(path)


def test_docs_list_is_json():
    data = payload(runner.invoke(app, ["docs", "list"]))
    topics = {topic["topic"] for topic in data["data"]["topics"]}
    assert {"overview", "workflow", "codegen", "troubleshooting"}.issubset(topics)


def test_agent_bootstrap_documents_install_and_control_loop():
    root = Path(__file__).resolve().parents[1]
    readme = (root / "README.md").read_text(encoding="utf-8")
    tutorial = (root / "docs" / "index.html").read_text(encoding="utf-8")
    for text in (readme, tutorial):
        assert "uv tool install --upgrade --force" in text
        assert "expectedparrot/green.git@main" in text
        assert "green guide" in text
        assert "green next" in text
        assert "Do not run" in text


def test_agent_envelope_and_canonical_next_loop(tmp_path):
    project = tmp_path / "study"
    initial = payload(runner.invoke(app, ["--project-dir", str(project), "next"]))
    assert initial["schema_version"] == "1.0"
    assert initial["argv"]
    assert initial["data"]["action"]["argv"][-3:] == ["init", "--type", "generic-conjoint"]
    assert initial["data"]["action"]["argv"][:2] == ["green", "--project-dir"]
    assert initial["next_steps"] == [initial["data"]["action"]]

    payload(runner.invoke(app, ["--project-dir", str(project), "init"]))
    guide_data = payload(runner.invoke(app, ["--project-dir", str(project), "guide"]))
    assert guide_data["data"]["authority"].startswith("Run `green next`")
    assert guide_data["data"]["documentation"]["tutorial"] == "docs/index.html"


def test_codegen_exposes_ep_handoff_contract(tmp_path):
    project = tmp_path / "study"
    payload(runner.invoke(app, ["--project-dir", str(project), "init"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "dimension", "add", "brand", "--type", "categorical"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "level", "add", "brand", "Dell", "HP"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "design", "generate", "--name", "main", "--method", "full-factorial", "--tasks-per-respondent", "4", "--alternatives", "2", "--versions", "1", "--seed", "42"]))
    generated = payload(runner.invoke(app, ["--project-dir", str(project), "field", "build", "--design", "main", "--job-name", "main", "--output-dir", str(project / "green_jobs/main")]))
    handoff = generated["data"]["manifest"]["handoff"]
    assert handoff["protocol"] == "green-edsl-handoff-v2"
    assert handoff["inspect"]["argv"] == ["ep", "inspect", str(project / "green_jobs/main/jobs.ep")]
    assert handoff["execute"]["argv"][:2] == ["ep", "run"]
    assert handoff["execute"]["requires_user_approval"] is True
    from edsl import Jobs, Survey
    assert isinstance(Jobs.git.load(project / "green_jobs/main/jobs.ep"), Jobs)
    assert isinstance(Survey.git.load(project / "green_jobs/main/survey.ep"), Survey)

    next_data = payload(runner.invoke(app, ["--project-dir", str(project), "next"]))
    assert next_data["data"]["action"]["argv"][-6:] == ["plan", "field", "--design", "main", "--job-name", "main"]


def test_exact_2x2x3_design_is_identifiable_with_none_and_seed_42(tmp_path):
    project = tmp_path / "study"
    payload(runner.invoke(app, ["--project-dir", str(project), "init"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "dimension", "add", "interview_style", "--type", "categorical"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "level", "add", "interview_style", "structured_follow_up", "adaptive_probing"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "dimension", "add", "analysis_output", "--type", "categorical"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "level", "add", "analysis_output", "summary_only", "full_transcript_plus_themes"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "dimension", "add", "monthly_price", "--type", "continuous", "--range", "10:50", "--grid-count", "3", "--role", "price"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "option", "none", "--enable"]))
    generated = payload(runner.invoke(app, ["--project-dir", str(project), "design", "generate", "--name", "main", "--method", "full-factorial", "--tasks-per-respondent", "6", "--alternatives", "3", "--versions", "1", "--seed", "42"]))
    diagnostics = generated["data"]["identifiability"]
    assert generated["data"]["design"]["params"]["actual_tasks_per_respondent"] == 4
    assert diagnostics["identifiable"] is True
    assert diagnostics["design_matrix"]["full_rank"] is True
    assert diagnostics["design_matrix"]["rank"] == diagnostics["design_matrix"]["columns"] == 4
    assert all(item["tasks_with_variation"] > 0 for item in diagnostics["terms"])
    assert diagnostics["none_option_comparison"]["with_none"]["rank"] >= diagnostics["design_matrix"]["rank"]
    validated = payload(runner.invoke(app, ["--project-dir", str(project), "design", "validate", "main"]))
    assert validated["data"]["valid"] is True


def test_rank_deficient_interaction_design_blocks_validate_fielding_next_and_estimation(tmp_path):
    project = tmp_path / "study"
    payload(runner.invoke(app, ["--project-dir", str(project), "init"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "dimension", "add", "brand", "--type", "categorical"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "level", "add", "brand", "A", "B"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "dimension", "add", "tier", "--type", "categorical"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "level", "add", "tier", "basic", "pro"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "interaction", "add", "brand", "tier"]))
    generated = payload(runner.invoke(app, ["--project-dir", str(project), "design", "generate", "--name", "main", "--method", "full-factorial", "--tasks-per-respondent", "2", "--alternatives", "2", "--versions", "1", "--seed", "42"]))
    assert generated["data"]["identifiability"]["identifiable"] is False
    assert any(issue["code"] == "DESIGN_MATRIX_RANK_DEFICIENT" for issue in generated["data"]["identifiability"]["blocking_issues"])

    validation = runner.invoke(app, ["--project-dir", str(project), "validate"])
    assert validation.exit_code == 2
    validation_error = json.loads(validation.output)["errors"][0]
    assert validation_error["code"] == "VALIDATION_FAILED"
    assert validation_error["context"]["blocking_issues"]

    next_data = payload(runner.invoke(app, ["--project-dir", str(project), "next"]))
    assert next_data["data"]["phase"] == "invalid-design"
    assert next_data["data"]["recommended"]["label"] == "Regenerate identifiable design"

    codegen = runner.invoke(app, ["--project-dir", str(project), "design", "codegen", "main", "--job-name", "main"])
    assert codegen.exit_code == 2
    plan = runner.invoke(app, ["--project-dir", str(project), "plan", "field", "--design", "main", "--job-name", "main"])
    assert plan.exit_code == 2

    payload(runner.invoke(app, ["--project-dir", str(project), "simulate", "stub", "--design", "main", "--name", "field", "--seed", "7", "--respondents", "2"]))
    refused = runner.invoke(app, ["--project-dir", str(project), "estimate", "mnl", "--data", "field", "--name", "mnl"])
    assert refused.exit_code == 2
    assert "identifiability" in json.loads(refused.output)["errors"][0]["context"]


def test_prohibited_and_small_profile_designs_expose_identifiability_truth(tmp_path):
    project = tmp_path / "study"
    payload(runner.invoke(app, ["--project-dir", str(project), "init"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "dimension", "add", "brand", "--type", "categorical"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "level", "add", "brand", "A", "B"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "dimension", "add", "tier", "--type", "categorical"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "level", "add", "tier", "basic", "pro"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "prohibit", "add", "--when", "brand=A", "--when", "tier=pro"]))
    generated = payload(runner.invoke(app, ["--project-dir", str(project), "design", "generate", "--name", "small", "--method", "full-factorial", "--tasks-per-respondent", "4", "--alternatives", "2", "--versions", "1", "--seed", "11"]))
    diagnostics = generated["data"]["identifiability"]
    assert {item["term"] for item in diagnostics["terms"]} == {"brand", "tier"}
    assert diagnostics["design_matrix"]["columns"] == 2
    assert isinstance(diagnostics["blocking_issues"], list)


def test_green_next_drives_complete_local_contract_without_help_probes(tmp_path, monkeypatch):
    project = tmp_path / "study"
    project.mkdir()
    monkeypatch.chdir(project)

    def next_action():
        return payload(runner.invoke(app, ["--project-dir", str(project), "next"]))["data"]

    def run_green_action(action):
        argv = action["recommended"]["argv"]
        assert argv[0] == "green"
        return payload(runner.invoke(app, argv[1:]))

    expected_phases = ["no-project", "definition-empty", "definition-incomplete", "agents-empty", "agents-populate", "design-ready", "fielding-ready"]
    for phase in expected_phases:
        action = next_action()
        assert action["phase"] == phase
        assert action["recommended"]["cwd"] == str(project.resolve())
        run_green_action(action)

    plan_action = next_action()
    assert plan_action["phase"] == "awaiting-fielding"
    plan = run_green_action(plan_action)
    stages = {item["stage"]: item for item in plan["data"]["plan"]["commands"]}
    assert stages["cost"]["argv"] == ["ep", "jobs", "cost", "jobs.ep"]
    assert stages["execute"]["requires_user_approval"] is True
    assert stages["import"]["argv"][:3] == ["green", "--project-dir", str(project.resolve())]

    paid_action = next_action()["recommended"]
    assert paid_action["argv"][:2] == ["ep", "run"]
    assert paid_action["requires_user_approval"] is True
    assert paid_action["may_spend_money"] is True

    # Supply a native Results package without executing the paid action.
    mapping = json.loads((project / "question-map.json").read_text())
    answers = {name: task["options"][0]["label"] for name, task in mapping.items()}
    write_results_ep(project / "results.ep", {"r001": answers})
    assert next_action()["recommended"]["label"] == "Register completed fielding results"
    run_green_action(next_action())
    assert next_action()["phase"] == "data-quality"
    run_green_action(next_action())
    assert next_action()["phase"] == "data-ready"
    run_green_action(next_action())
    assert next_action()["phase"] == "report-ready"
    run_green_action(next_action())
    run_green_action(next_action())
    final = next_action()
    assert final["phase"] == "verification-ready"
    verified = runner.invoke(app, final["recommended"]["argv"][1:])
    assert verified.exit_code == 0, verified.output


def test_plan_progress_is_jsonl_on_stderr(tmp_path):
    project = tmp_path / "study"
    payload(runner.invoke(app, ["--project-dir", str(project), "init"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "dimension", "add", "brand", "--type", "categorical"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "level", "add", "brand", "Dell", "HP"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "design", "generate", "--name", "main", "--method", "full-factorial", "--tasks-per-respondent", "4", "--alternatives", "2", "--versions", "1", "--seed", "42"]))
    result = runner.invoke(app, ["--project-dir", str(project), "--jsonl-progress", "plan", "field", "--design", "main", "--job-name", "main"])
    data, end = json.JSONDecoder().raw_decode(result.output)
    assert data["status"] == "ok"
    progress_lines = [json.loads(line) for line in result.output[end:].splitlines() if line.strip()]
    assert [line["stage"] for line in progress_lines] == ["start", "write", "complete"]


def test_stable_schema_columns_keep_core_prefix():
    columns = stable_columns_for(
        "edsl-responses-v1",
        [
            {
                "answer_text": "brand=Dell",
                "choice": True,
                "custom": "x",
                "alternative_id": 1,
                "task_id": 1,
                "respondent_id": "r1",
                "version": 1,
            }
        ],
    )
    assert columns[:6] == ["respondent_id", "version", "task_id", "alternative_id", "choice", "answer_text"]
    assert columns[-1] == "custom"


def test_market_simulation_uses_interaction_coefficients():
    result = simulate_market(
        {
            "coefficients": [
                {"dimension": "brand", "level": "Dell", "estimate": 0.0},
                {"dimension": "ram", "level": "16GB", "estimate": 0.0},
                {"dimension": "brand:ram", "level": "Dell|16GB", "estimate": 2.0},
            ]
        },
        {"name": "m", "products": {"dell_16": {"brand": "Dell", "ram": "16GB"}, "dell_32": {"brand": "Dell", "ram": "32GB"}}},
    )
    assert result["products"][0]["product"] == "dell_16"
    rfc = simulate_market(
        {
            "coefficients": [
                {"dimension": "brand", "level": "Dell", "estimate": 1.0},
                {"dimension": "brand", "level": "HP", "estimate": 0.0},
            ]
        },
        {"name": "m", "products": {"dell": {"brand": "Dell"}, "hp": {"brand": "HP"}}},
        rule="rfc",
        draws=20,
        seed=123,
    )
    assert rfc["rule"] == "rfc"
    assert rfc["draws"] == 20
    assert sum(row["draw_count"] for row in rfc["products"]) == 20
    assert abs(sum(row["share"] for row in rfc["products"]) - 1.0) < 1e-9


def test_market_sensitivity_for_categorical_and_continuous_values(tmp_path):
    project = tmp_path / "study"
    payload(runner.invoke(app, ["--project-dir", str(project), "init"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "dimension", "add", "brand", "--type", "categorical"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "level", "add", "brand", "Dell", "HP"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "dimension", "add", "price", "--type", "continuous", "--range", "1000:2000", "--grid-count", "3", "--role", "price", "--unit", "USD"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "design", "generate", "--name", "main", "--method", "full-factorial", "--tasks-per-respondent", "12", "--alternatives", "3", "--versions", "1", "--seed", "42"]))
    design_payload = read_table_payload(project / ".green" / "designs" / "main" / "design.parquet")
    grouped = {}
    for row in design_payload["rows"]:
        grouped.setdefault((row["version"], row["task_id"]), []).append(row)
    responses = []
    for rows in grouped.values():
        chosen = min(rows, key=lambda row: (row["price"], 0 if row["brand"] == "Dell" else 1))
        for row in rows:
            responses.append({
                "respondent_id": "r1",
                "version": row["version"],
                "task_id": row["task_id"],
                "alternative_id": row["alternative_id"],
                "choice": row["alternative_id"] == chosen["alternative_id"],
            })
    design_hash = payload(runner.invoke(app, ["--project-dir", str(project), "show", "main"]))["data"]["entity"]["matches"][0]["value"]["artifact_hash"]
    data_file = project / "responses.json"
    data_file.write_text(json.dumps({"design_hash": design_hash, "responses": responses}) + "\n", encoding="utf-8")
    payload(runner.invoke(app, ["--project-dir", str(project), "data", "import", "responses.json", "--design", "main", "--name", "field"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "estimate", "mnl", "--data", "field", "--name", "mnl"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "market", "create", "laptops"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "market", "add-product", "laptops", "dell", "brand=Dell", "price=1000"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "market", "add-product", "laptops", "hp", "brand=HP", "price=1500"]))

    categorical = payload(runner.invoke(app, ["--project-dir", str(project), "market", "sensitivity", "mnl", "--market", "laptops", "--vary", "dell.brand", "--values", "Dell,HP"]))
    assert [row["value"] for row in categorical["data"]["sensitivity"]["values"]] == ["Dell", "HP"]
    continuous = payload(runner.invoke(app, ["--project-dir", str(project), "market", "sensitivity", "mnl", "--market", "laptops", "--vary", "dell.price", "--range", "1000:2000:500"]))
    assert [row["value"] for row in continuous["data"]["sensitivity"]["values"]] == [1000.0, 1500.0, 2000.0]
    shares = [row["share"] for row in continuous["data"]["sensitivity"]["values"]]
    assert shares[0] == continuous["data"]["sensitivity"]["baseline_share"]
    assert shares[0] > shares[-1]
    share_opt = payload(
        runner.invoke(
            app,
            [
                "--project-dir",
                str(project),
                "market",
                "optimize",
                "mnl",
                "--market",
                "laptops",
                "--product",
                "dell",
                "--maximize",
                "share",
                "--attributes",
                "brand,price",
            ],
        )
    )
    assert share_opt["data"]["optimization"]["n_evaluated"] == 6
    assert share_opt["data"]["optimization"]["best"]["configuration"]["price"] == 1000.0
    revenue_opt = payload(
        runner.invoke(
            app,
            [
                "--project-dir",
                str(project),
                "market",
                "optimize",
                "mnl",
                "--market",
                "laptops",
                "--product",
                "dell",
                "--maximize",
                "revenue",
                "--attributes",
                "brand,price",
                "--top",
                "2",
            ],
        )
    )
    assert revenue_opt["data"]["optimization"]["objective"] == "revenue"
    assert len(revenue_opt["data"]["optimization"]["top"]) == 2


def test_validate_detects_artifact_and_event_hash_drift(tmp_path):
    project = tmp_path / "study"
    payload(runner.invoke(app, ["--project-dir", str(project), "init"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "dimension", "add", "brand", "--type", "categorical"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "level", "add", "brand", "Dell", "HP"]))
    payload(
        runner.invoke(
            app,
            [
                "--project-dir",
                str(project),
                "design",
                "generate",
                "--name",
                "main",
                "--method",
                "full-factorial",
                "--tasks-per-respondent",
                "4",
                "--alternatives",
                "2",
                "--versions",
                "1",
                "--seed",
                "42",
            ],
        )
    )

    valid = payload(runner.invoke(app, ["--project-dir", str(project), "validate"]))
    assert valid["data"]["valid"] is True

    (project / ".green" / "designs" / "main" / "design.parquet").write_text('{"tampered": true}\n', encoding="utf-8")
    invalid_artifact = payload(runner.invoke(app, ["--project-dir", str(project), "validate"]))
    assert invalid_artifact["data"]["valid"] is False
    assert any(issue["code"] == "ARTIFACT_HASH_MISMATCH" for issue in invalid_artifact["data"]["issues"])

    event_file = project / ".green" / "events" / "00000002.json"
    event = json.loads(event_file.read_text(encoding="utf-8"))
    event["payload"]["name"] = "mutated_brand"
    event_file.write_text(json.dumps(event, indent=2) + "\n", encoding="utf-8")
    invalid_log = payload(runner.invoke(app, ["--project-dir", str(project), "validate"]))
    assert any(issue["code"] == "LOG_HASH_MISMATCH" for issue in invalid_log["data"]["issues"])


def test_mutation_surfaces_are_event_backed(tmp_path):
    project = tmp_path / "study"
    payload(runner.invoke(app, ["--project-dir", str(project), "init"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "dimension", "add", "brand", "--type", "categorical"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "level", "add", "brand", "Dell", "HP", "Apple"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "level", "rename", "brand", "HP", "Lenovo"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "level", "remove", "brand", "Apple"]))
    levels = payload(runner.invoke(app, ["--project-dir", str(project), "level", "list", "brand"]))
    assert levels["data"]["levels"] == ["Dell", "Lenovo"]

    payload(runner.invoke(app, ["--project-dir", str(project), "agent-list", "create", "panel"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "agent", "add", "panel", "--persona", "buyer", "--trait", "segment=value"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "agent-list", "clone", "panel", "panel_copy"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "agent", "remove", "panel_copy", "--persona", "buyer"]))
    panel_copy = payload(runner.invoke(app, ["--project-dir", str(project), "agent-list", "show", "panel_copy"]))
    assert panel_copy["data"]["agent_list"]["agents"] == []
    payload(runner.invoke(app, ["--project-dir", str(project), "agent-list", "delete", "panel_copy", "--force"]))
    deleted_panel = runner.invoke(app, ["--project-dir", str(project), "agent-list", "show", "panel_copy"])
    assert deleted_panel.exit_code != 0

    payload(runner.invoke(app, ["--project-dir", str(project), "market", "create", "laptops"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "market", "add-product", "laptops", "dell", "brand=Dell"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "market", "update-product", "laptops", "dell", "ram=16GB"]))
    market = payload(runner.invoke(app, ["--project-dir", str(project), "market", "show", "laptops"]))
    assert market["data"]["market"]["products"]["dell"] == {"brand": "Dell", "ram": "16GB"}
    payload(runner.invoke(app, ["--project-dir", str(project), "market", "clone", "laptops", "laptops_copy"]))
    markets = payload(runner.invoke(app, ["--project-dir", str(project), "market", "list"]))
    assert {item["name"] for item in markets["data"]["markets"]} == {"laptops", "laptops_copy"}
    payload(runner.invoke(app, ["--project-dir", str(project), "market", "remove-product", "laptops_copy", "dell", "--force"]))
    empty_market = payload(runner.invoke(app, ["--project-dir", str(project), "market", "show", "laptops_copy"]))
    assert empty_market["data"]["market"]["products"] == {}
    payload(runner.invoke(app, ["--project-dir", str(project), "market", "delete", "laptops_copy", "--force"]))
    deleted_market = runner.invoke(app, ["--project-dir", str(project), "market", "show", "laptops_copy"])
    assert deleted_market.exit_code != 0


def test_data_quality_detects_choice_row_problems(tmp_path):
    project = tmp_path / "study"
    payload(runner.invoke(app, ["--project-dir", str(project), "init"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "dimension", "add", "brand", "--type", "categorical"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "level", "add", "brand", "Dell", "HP"]))
    design = payload(
        runner.invoke(
            app,
            [
                "--project-dir",
                str(project),
                "design",
                "generate",
                "--name",
                "main",
                "--method",
                "full-factorial",
                "--tasks-per-respondent",
                "4",
                "--alternatives",
                "2",
                "--versions",
                "1",
                "--seed",
                "42",
            ],
        )
    )
    bad = {
        "design_hash": design["data"]["design"]["artifact_hash"],
        "responses": [
            {"respondent_id": "r1", "version": 1, "task_id": 1, "alternative_id": 1, "choice": True},
            {"respondent_id": "r1", "version": 1, "task_id": 1, "alternative_id": 1, "choice": True},
            {"respondent_id": "r1", "version": 1, "task_id": 1, "alternative_id": 99, "choice": False},
        ],
    }
    bad_file = project / "bad.json"
    bad_file.write_text(json.dumps(bad) + "\n", encoding="utf-8")
    payload(runner.invoke(app, ["--project-dir", str(project), "data", "import", "bad.json", "--design", "main", "--name", "bad_run"]))
    quality = payload(runner.invoke(app, ["--project-dir", str(project), "data", "quality", "bad_run"]))
    codes = {issue["code"] for issue in quality["data"]["issues"]}
    assert quality["data"]["valid"] is False
    assert {"DUPLICATE_RESPONSE_ROW", "UNKNOWN_ALTERNATIVE", "INVALID_CHOICE_COUNT"}.issubset(codes)
    assert any(warning["code"] == "MISSING_RESPONSE_TIME" for warning in quality["warnings"])


def test_invalid_choice_data_blocks_next_and_estimators_without_explicit_policy(tmp_path):
    project = tmp_path / "study"
    payload(runner.invoke(app, ["--project-dir", str(project), "init"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "dimension", "add", "brand", "--type", "categorical"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "level", "add", "brand", "Dell", "HP", "Lenovo"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "design", "generate", "--name", "main", "--method", "full-factorial", "--tasks-per-respondent", "3", "--alternatives", "2", "--versions", "1", "--seed", "42"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "simulate", "stub", "--design", "main", "--name", "source", "--seed", "7", "--respondents", "2"]))
    rows = read_table_payload(project / ".green" / "data" / "source" / "responses.parquet")["responses"]
    for row in rows:
        if row["respondent_id"] == "stub_0001" and row["task_id"] == 1:
            row["choice"] = False
    source = project / "invalid.json"
    design_hash = payload(runner.invoke(app, ["--project-dir", str(project), "show", "main"]))["data"]["entity"]["matches"][0]["value"]["artifact_hash"]
    source.write_text(json.dumps({"design_hash": design_hash, "responses": rows}) + "\n", encoding="utf-8")
    payload(runner.invoke(app, ["--project-dir", str(project), "data", "import", "invalid.json", "--design", "main", "--name", "field"]))

    quality = payload(runner.invoke(app, ["--project-dir", str(project), "data", "quality", "field"]))
    assert quality["data"]["valid"] is False
    issue = next(item for item in quality["data"]["blocking_issues"] if item["code"] == "TASK_CHOICE_COUNT_INVALID")
    assert issue["observed"] == 0
    assert quality["data"]["counts"]["tasks_invalid"] == 1

    next_result = payload(runner.invoke(app, ["--project-dir", str(project), "next"]))
    assert next_result["data"]["phase"] == "data-invalid"
    assert next_result["data"]["blockers"]
    assert "estimate" not in next_result["data"]["recommended"]["argv"]

    refused = runner.invoke(app, ["--project-dir", str(project), "estimate", "mnl", "--data", "field", "--name", "blocked"])
    assert refused.exit_code == 2
    assert json.loads(refused.output)["errors"][0]["code"] == "VALIDATION_FAILED"
    for estimator in ("hb", "latent-class"):
        refused_other = runner.invoke(app, ["--project-dir", str(project), "estimate", estimator, "--data", "field", "--name", f"blocked_{estimator}"])
        assert refused_other.exit_code == 2

    fitted = payload(runner.invoke(app, ["--project-dir", str(project), "estimate", "mnl", "--data", "field", "--name", "mnl", "--missing-choice-policy", "drop-task"]))
    coverage = fitted["data"]["diagnostics"]["coverage"]
    assert coverage["missing_choice_policy"] == "drop-task"
    assert coverage["tasks_excluded"] == 1
    assert coverage["quality_valid_before_fit"] is False


def test_selected_none_is_valid_but_null_choice_is_not(tmp_path):
    project = tmp_path / "study"
    payload(runner.invoke(app, ["--project-dir", str(project), "init"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "dimension", "add", "brand", "--type", "categorical"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "level", "add", "brand", "Dell", "HP"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "option", "none", "--enable"]))
    design = payload(runner.invoke(app, ["--project-dir", str(project), "design", "generate", "--name", "main", "--method", "full-factorial", "--tasks-per-respondent", "2", "--alternatives", "2", "--versions", "1", "--seed", "42"]))
    design_rows = read_table_payload(project / ".green" / "designs" / "main" / "design.parquet")["rows"]
    responses = []
    for row in design_rows:
        responses.append({"respondent_id": "r1", "version": row["version"], "task_id": row["task_id"], "alternative_id": row["alternative_id"], "choice": bool(row.get("is_none"))})
    source = project / "none.json"
    source.write_text(json.dumps({"design_hash": design["data"]["design"]["artifact_hash"], "responses": responses}) + "\n", encoding="utf-8")
    payload(runner.invoke(app, ["--project-dir", str(project), "data", "import", "none.json", "--design", "main", "--name", "none_run"]))
    quality = payload(runner.invoke(app, ["--project-dir", str(project), "data", "quality", "none_run"]))
    assert quality["data"]["valid"] is True
    assert quality["data"]["counts"]["tasks_complete"] == quality["data"]["counts"]["tasks_expected"]


def test_report_inventory_verifies_integrity_freshness_and_required_kinds(tmp_path):
    project = tmp_path / "study"
    payload(runner.invoke(app, ["--project-dir", str(project), "init"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "dimension", "add", "brand", "--type", "categorical"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "level", "add", "brand", "Dell", "HP", "Lenovo"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "design", "generate", "--name", "main", "--method", "full-factorial", "--tasks-per-respondent", "3", "--alternatives", "2", "--versions", "1", "--seed", "42"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "simulate", "stub", "--design", "main", "--name", "field", "--seed", "9", "--respondents", "3"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "data", "quality", "field"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "estimate", "mnl", "--data", "field", "--name", "mnl"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "report", "save", "--name", "mnl_partworths", "--kind", "partworths", "--input", "mnl"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "report", "save", "--name", "mnl_importance", "--kind", "importance", "--input", "mnl"]))

    listed = payload(runner.invoke(app, ["--project-dir", str(project), "report", "list"]))
    assert {item["kind"] for item in listed["data"]["reports"]} == {"partworths", "importance"}
    assert all(item["exists"] and item["nonempty"] and item["fresh"] and item["integrity_ok"] for item in listed["data"]["reports"])
    verified = runner.invoke(app, ["--project-dir", str(project), "validate", "--require-report", "partworths", "--require-report", "importance"])
    assert verified.exit_code == 0, verified.output

    report_path = project / ".green" / "reports" / "mnl_importance" / "data.json"
    report_path.write_text("{}\n", encoding="utf-8")
    corrupted = payload(runner.invoke(app, ["--project-dir", str(project), "report", "list"]))
    assert any(issue["code"] == "REPORT_HASH_MISMATCH" for issue in corrupted["data"]["issues"])
    gate = runner.invoke(app, ["--project-dir", str(project), "validate", "--require-report", "importance"])
    assert gate.exit_code == 2

    payload(runner.invoke(app, ["--project-dir", str(project), "report", "delete", "mnl_importance", "--force"]))
    after_delete = payload(runner.invoke(app, ["--project-dir", str(project), "report", "list"]))
    assert {item["name"] for item in after_delete["data"]["reports"]} == {"mnl_partworths"}


def test_option_none_design_and_codegen(tmp_path):
    project = tmp_path / "study"
    payload(runner.invoke(app, ["--project-dir", str(project), "init"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "dimension", "add", "brand", "--type", "categorical"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "level", "add", "brand", "Dell", "HP"]))
    enabled = payload(runner.invoke(app, ["--project-dir", str(project), "option", "none", "--enable"]))
    assert enabled["data"]["enabled"] is True
    design = payload(
        runner.invoke(
            app,
            [
                "--project-dir",
                str(project),
                "design",
                "generate",
                "--name",
                "main",
                "--method",
                "full-factorial",
                "--tasks-per-respondent",
                "4",
                "--alternatives",
                "2",
                "--versions",
                "1",
                "--seed",
                "42",
            ],
        )
    )
    assert design["data"]["n_rows"] == 3
    design_payload = read_table_payload(project / ".green" / "designs" / "main" / "design.parquet")
    none_rows = [row for row in design_payload["rows"] if row["is_none"]]
    assert len(none_rows) == 1
    assert none_rows[0]["brand"] is None

    built = payload(runner.invoke(app, ["--project-dir", str(project), "field", "build", "--design", "main", "--job-name", "main", "--output-dir", str(project / "green_jobs/main")]))
    assert built["artifacts"]["output_dir"].endswith("green_jobs/main")
    mapping = json.loads((project / "green_jobs/main/question-map.json").read_text())
    assert any(option["label"] == "None of these" for task in mapping.values() for option in task["options"])
    answers = {name: task["options"][0]["label"] for name, task in mapping.items()}
    write_results_ep(project / "green_jobs/main/results.ep", {"r001": answers, "r002": answers, "r003": answers})
    imported = payload(runner.invoke(app, ["--project-dir", str(project), "data", "import-edsl", "green_jobs/main/results.ep", "--design", "main", "--job-name", "main", "--name", "field_run"]))
    assert imported["data"]["data"]["n_response_rows"] == 9
    quality = payload(runner.invoke(app, ["--project-dir", str(project), "data", "quality", "field_run"]))
    assert quality["data"]["valid"] is True


def test_continuous_dimensions_generate_candidate_grid(tmp_path):
    project = tmp_path / "study"
    payload(runner.invoke(app, ["--project-dir", str(project), "init"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "dimension", "add", "brand", "--type", "categorical"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "level", "add", "brand", "Dell", "HP"]))
    payload(
        runner.invoke(
            app,
            [
                "--project-dir",
                str(project),
                "dimension",
                "add",
                "price",
                "--type",
                "continuous",
                "--range",
                "1000:2000",
                "--unit",
                "USD",
                "--role",
                "price",
                "--utility",
                "linear",
                "--grid-count",
                "3",
            ],
        )
    )
    payload(runner.invoke(app, ["--project-dir", str(project), "design", "generate", "--name", "main", "--method", "full-factorial", "--tasks-per-respondent", "12", "--alternatives", "3", "--versions", "1", "--seed", "42"]))
    design_payload = read_table_payload(project / ".green" / "designs" / "main" / "design.parquet")
    prices = {row["price"] for row in design_payload["rows"]}
    assert prices == {1000.0, 1500.0, 2000.0}
    grouped = {}
    for row in design_payload["rows"]:
        grouped.setdefault((row["version"], row["task_id"]), []).append(row)
    responses = []
    for rows in grouped.values():
        chosen = min(rows, key=lambda row: (row["price"], 0 if row["brand"] == "Dell" else 1))
        for row in rows:
            responses.append({
                "respondent_id": "r1",
                "version": row["version"],
                "task_id": row["task_id"],
                "alternative_id": row["alternative_id"],
                "choice": row["alternative_id"] == chosen["alternative_id"],
            })
    design_hash = payload(runner.invoke(app, ["--project-dir", str(project), "show", "main"]))["data"]["entity"]["matches"][0]["value"]["artifact_hash"]
    data_file = project / "responses.json"
    data_file.write_text(json.dumps({"design_hash": design_hash, "responses": responses}) + "\n", encoding="utf-8")
    payload(runner.invoke(app, ["--project-dir", str(project), "data", "import", "responses.json", "--design", "main", "--name", "field"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "estimate", "mnl", "--data", "field", "--name", "mnl"]))
    wtp = payload(runner.invoke(app, ["--project-dir", str(project), "report", "wtp", "mnl", "--price-dimension", "price", "--attribute", "brand"]))
    assert wtp["data"]["price_dimension"] == "price"
    assert wtp["data"]["price_slope"] < 0
    assert {row["dimension"] for row in wtp["data"]["wtp"]} == {"brand"}
    saved_wtp = payload(runner.invoke(app, ["--project-dir", str(project), "report", "save", "--name", "wtp_main", "--kind", "wtp", "--input", "mnl", "--attribute", "brand"]))
    assert saved_wtp["artifacts"]["report"].endswith("report.md")

    partworth_project = tmp_path / "partworth"
    payload(runner.invoke(app, ["--project-dir", str(partworth_project), "init"]))
    payload(runner.invoke(app, ["--project-dir", str(partworth_project), "dimension", "add", "price", "--type", "continuous", "--range", "900:1500", "--utility", "partworth"]))
    payload(runner.invoke(app, ["--project-dir", str(partworth_project), "level", "add", "price", "999", "1299"]))
    payload(runner.invoke(app, ["--project-dir", str(partworth_project), "dimension", "add", "brand", "--type", "categorical"]))
    payload(runner.invoke(app, ["--project-dir", str(partworth_project), "level", "add", "brand", "Dell", "HP"]))
    payload(runner.invoke(app, ["--project-dir", str(partworth_project), "design", "generate", "--name", "main", "--method", "full-factorial", "--tasks-per-respondent", "12", "--alternatives", "2", "--versions", "1", "--seed", "42"]))
    partworth_payload = read_table_payload(partworth_project / ".green" / "designs" / "main" / "design.parquet")
    assert {row["price"] for row in partworth_payload["rows"]} == {999.0, 1299.0}


def test_prohibitions_filter_generated_design_rows(tmp_path):
    project = tmp_path / "study"
    payload(runner.invoke(app, ["--project-dir", str(project), "init"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "dimension", "add", "brand", "--type", "categorical"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "level", "add", "brand", "Dell", "Apple"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "dimension", "add", "price", "--type", "continuous", "--range", "1000:2000", "--grid-count", "2"]))
    prohibited = payload(runner.invoke(app, ["--project-dir", str(project), "prohibit", "add", "--when", "brand=Apple", "--when", "price=2000.0"]))
    assert prohibited["data"]["prohibition"]["id"] == "p001"
    listed = payload(runner.invoke(app, ["--project-dir", str(project), "prohibit", "list"]))
    assert len(listed["data"]["prohibitions"]) == 1
    payload(runner.invoke(app, ["--project-dir", str(project), "design", "generate", "--name", "main", "--method", "full-factorial", "--tasks-per-respondent", "12", "--alternatives", "3", "--versions", "1", "--seed", "42"]))
    design_payload = read_table_payload(project / ".green" / "designs" / "main" / "design.parquet")
    assert not any(row["brand"] == "Apple" and row["price"] == 2000.0 for row in design_payload["rows"])

    project_removed = tmp_path / "removed"
    payload(runner.invoke(app, ["--project-dir", str(project_removed), "init"]))
    payload(runner.invoke(app, ["--project-dir", str(project_removed), "dimension", "add", "brand", "--type", "categorical"]))
    payload(runner.invoke(app, ["--project-dir", str(project_removed), "level", "add", "brand", "Dell", "Apple"]))
    payload(runner.invoke(app, ["--project-dir", str(project_removed), "dimension", "add", "price", "--type", "continuous", "--range", "1000:2000", "--grid-count", "2"]))
    payload(runner.invoke(app, ["--project-dir", str(project_removed), "prohibit", "add", "--when", "brand=Apple", "--when", "price=2000.0"]))
    payload(runner.invoke(app, ["--project-dir", str(project_removed), "prohibit", "remove", "p001"]))
    payload(runner.invoke(app, ["--project-dir", str(project_removed), "design", "generate", "--name", "main", "--method", "full-factorial", "--tasks-per-respondent", "12", "--alternatives", "3", "--versions", "1", "--seed", "42"]))
    removed_payload = read_table_payload(project_removed / ".green" / "designs" / "main" / "design.parquet")
    assert any(row["brand"] == "Apple" and row["price"] == 2000.0 for row in removed_payload["rows"])


def test_constraints_are_reported_in_model_diagnostics(tmp_path):
    project = tmp_path / "study"
    payload(runner.invoke(app, ["--project-dir", str(project), "init"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "dimension", "add", "price", "--type", "continuous", "--range", "1000:2000", "--grid-count", "3"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "dimension", "add", "brand", "--type", "categorical"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "level", "add", "brand", "Dell", "HP"]))
    constraint = payload(runner.invoke(app, ["--project-dir", str(project), "constraint", "add", "price", "--monotone", "decreasing"]))
    assert constraint["data"]["constraint"] == {"dimension": "price", "kind": "decreasing"}
    listed = payload(runner.invoke(app, ["--project-dir", str(project), "constraint", "list"]))
    assert len(listed["data"]["constraints"]) == 1
    payload(runner.invoke(app, ["--project-dir", str(project), "design", "generate", "--name", "main", "--method", "full-factorial", "--tasks-per-respondent", "12", "--alternatives", "3", "--versions", "1", "--seed", "42"]))

    design_rows = read_table_payload(project / ".green" / "designs" / "main" / "design.parquet")["rows"]
    best_by_task = {}
    for row in design_rows:
        key = (row["version"], row["task_id"])
        best_by_task[key] = max(best_by_task.get(key, row), row, key=lambda item: (item["price"], -item["alternative_id"]))
    responses = []
    for row in design_rows:
        responses.append({
            "respondent_id": "r1",
            "version": row["version"],
            "task_id": row["task_id"],
            "alternative_id": row["alternative_id"],
                "choice": row["alternative_id"] == best_by_task[(row["version"], row["task_id"])]["alternative_id"],
        })
    data_file = project / "responses.json"
    design_hash = payload(runner.invoke(app, ["--project-dir", str(project), "show", "main"]))["data"]["entity"]["matches"][0]["value"]["artifact_hash"]
    data_file.write_text(json.dumps({"design_hash": design_hash, "responses": responses}) + "\n", encoding="utf-8")
    payload(runner.invoke(app, ["--project-dir", str(project), "data", "import", "responses.json", "--design", "main", "--name", "field"]))
    model = payload(runner.invoke(app, ["--project-dir", str(project), "estimate", "mnl", "--data", "field", "--name", "mnl"]))
    constraint_checks = model["data"]["diagnostics"]["constraints"]
    assert constraint_checks[0]["dimension"] == "price"
    assert constraint_checks[0]["valid"] is False
    assert constraint_checks[0]["violations"]

    payload(runner.invoke(app, ["--project-dir", str(project), "constraint", "remove", "price"]))
    listed_after = payload(runner.invoke(app, ["--project-dir", str(project), "constraint", "list"]))
    assert listed_after["data"]["constraints"] == []


def test_interactions_and_reference_levels_flow_into_model(tmp_path):
    project = tmp_path / "study"
    payload(runner.invoke(app, ["--project-dir", str(project), "init"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "dimension", "add", "brand", "--type", "categorical"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "level", "add", "brand", "Dell", "Apple"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "dimension", "add", "ram", "--type", "categorical", "--ordered"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "level", "add", "ram", "16GB", "32GB"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "interaction", "add", "brand", "ram"]))
    refs = payload(runner.invoke(app, ["--project-dir", str(project), "reference-levels", "set", "brand", "Dell"]))
    assert refs["data"]["values"] == ["Dell"]
    interactions = payload(runner.invoke(app, ["--project-dir", str(project), "interaction", "list"]))
    assert interactions["data"]["interactions"] == [{"dimensions": ["brand", "ram"]}]
    payload(runner.invoke(app, ["--project-dir", str(project), "design", "generate", "--name", "main", "--method", "full-factorial", "--tasks-per-respondent", "12", "--alternatives", "3", "--versions", "1", "--seed", "42"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "simulate", "stub", "--design", "main", "--name", "stub", "--seed", "9", "--respondents", "2"]))
    model = payload(runner.invoke(app, ["--project-dir", str(project), "estimate", "mnl", "--data", "stub", "--name", "mnl"]))
    assert model["data"]["diagnostics"]["interactions"] == [{"dimensions": ["brand", "ram"]}]
    assert model["data"]["diagnostics"]["reference_levels"] == {"brand": ["Dell"]}
    partworths = payload(runner.invoke(app, ["--project-dir", str(project), "report", "partworths", "mnl"]))
    assert any(row.get("interaction") for row in partworths["data"]["partworths"])
    payload(runner.invoke(app, ["--project-dir", str(project), "interaction", "remove", "brand", "ram"]))
    assert payload(runner.invoke(app, ["--project-dir", str(project), "interaction", "list"]))["data"]["interactions"] == []


def test_generic_conjoint_codegen_and_import_flow(tmp_path):
    project = tmp_path / "study"
    payload(runner.invoke(app, ["--project-dir", str(project), "init"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "dimension", "add", "brand", "--type", "categorical"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "level", "add", "brand", "Dell", "HP", "Lenovo"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "agent-list", "create", "panel"]))
    payload(
        runner.invoke(
            app,
            [
                "--project-dir",
                str(project),
                "agent",
                "add",
                "panel",
                "--persona",
                "budget_buyer",
                "--trait",
                "segment=budget",
            ],
        )
    )
    payload(
        runner.invoke(
            app,
            [
                "--project-dir",
                str(project),
                "agent",
                "add",
                "panel",
                "--persona",
                "power_user",
                "--trait",
                "segment=performance",
            ],
        )
    )
    panel = payload(runner.invoke(app, ["--project-dir", str(project), "agent-list", "show", "panel"]))
    assert len(panel["data"]["agent_list"]["agents"]) == 2
    valid = payload(runner.invoke(app, ["--project-dir", str(project), "validate"]))
    assert valid["data"]["valid"] is True

    design = payload(
        runner.invoke(
            app,
            [
                "--project-dir",
                str(project),
                "design",
                "generate",
                "--name",
                "main",
                "--method",
                "full-factorial",
                "--tasks-per-respondent",
                "12",
                "--alternatives",
                "3",
                "--versions",
                "1",
                "--seed",
                "42",
            ],
        )
    )
    assert design["data"]["n_rows"] == 3
    assert (project / ".green" / "designs" / "main" / "design.parquet").exists()

    show_at = payload(runner.invoke(app, ["--project-dir", str(project), "show", "--at", "seq:1"]))
    assert show_at["data"]["state"]["dimensions"] == {}

    show_design = payload(runner.invoke(app, ["--project-dir", str(project), "show", "main"]))
    assert show_design["data"]["entity"]["matches"][0]["kind"] == "design"

    described = payload(runner.invoke(app, ["--project-dir", str(project), "describe", ".green/designs/main/design.parquet"]))
    assert described["data"]["producing_event"]["type"] == "design.generated"
    assert described["data"]["artifact"]["hash"] == design["data"]["design"]["artifact_hash"]

    current = payload(runner.invoke(app, ["--project-dir", str(project), "status"]))
    diffed = payload(runner.invoke(app, ["--project-dir", str(project), "diff", "seq:1", f"seq:{current['data']['state']['head_seq']}"]))
    assert "dimensions" in diffed["data"]["changes"]
    assert "designs" in diffed["data"]["changes"]

    stub = payload(runner.invoke(app, ["--project-dir", str(project), "simulate", "stub", "--design", "main", "--name", "stub_run", "--seed", "7", "--respondents", "2"]))
    assert stub["data"]["data"]["n_respondents"] == 2
    exported = payload(runner.invoke(app, ["--project-dir", str(project), "data", "export", "stub_run", "--format", "csv"]))
    assert "respondent_id" in exported["data"]["content"]
    stub_payload = read_table_payload(project / ".green" / "data" / "stub_run" / "responses.parquet")
    normalized_file = project / "normalized.json"
    normalized_file.write_text(json.dumps({"design_hash": design["data"]["design"]["artifact_hash"], "responses": stub_payload["responses"]}) + "\n", encoding="utf-8")
    imported_stub = payload(runner.invoke(app, ["--project-dir", str(project), "data", "import", "normalized.json", "--design", "main", "--name", "normalized_run"]))
    assert imported_stub["data"]["data"]["n_response_rows"] == stub["data"]["data"]["n_response_rows"]

    built = payload(runner.invoke(app, ["--project-dir", str(project), "field", "build", "--design", "main", "--job-name", "main", "--agent-list", "panel", "--output-dir", str(project / "green_jobs/main")]))
    assert built["artifacts"]["output_dir"].endswith("green_jobs/main")
    assert built["data"]["manifest"]["agent_list"]["name"] == "panel"
    from edsl import AgentList, Jobs, Survey
    assert isinstance(Survey.git.load(project / "green_jobs/main/survey.ep"), Survey)
    assert isinstance(AgentList.git.load(project / "green_jobs/main/agent_list.ep"), AgentList)
    assert isinstance(Jobs.git.load(project / "green_jobs/main/jobs.ep"), Jobs)
    assert built["data"]["manifest"]["humanize"]["create"]["argv"][:3] == ["ep", "humanize", "create"]

    mapping = json.loads((project / "green_jobs/main/question-map.json").read_text())
    answers = {name: task["options"][0]["label"] for name, task in mapping.items()}
    write_results_ep(
        project / "green_jobs/main/results.ep",
        {"r001": answers, "r002": answers},
        {"r001": {"persona": "budget_buyer", "segment": "budget"}, "r002": {"persona": "power_user", "segment": "performance"}},
    )

    plan = payload(runner.invoke(app, ["--project-dir", str(project), "plan", "field", "--design", "main", "--job-name", "main"]))
    assert plan["data"]["plan"]["requires_user_approval"] is True
    assert plan["data"]["plan"]["estimates"]["external_model_calls"] > 0
    assert plan["artifacts"]["plan"].endswith(".json")

    run_result = runner.invoke(app, ["--project-dir", str(project), "workflow", "phase"])
    assert payload(run_result)["data"]["phase"] == "data-quality"

    imported = payload(
        runner.invoke(
            app,
            [
                "--project-dir",
                str(project),
                "data",
                "import-edsl",
                "green_jobs/main/results.ep",
                "--design",
                "main",
                "--job-name",
                "main",
                "--name",
                "field_run_1",
            ],
        )
    )
    assert imported["data"]["data"]["n_respondents"] == 2
    assert imported["data"]["data"]["n_response_rows"] > 0
    assert imported["data"]["data"]["n_agent_traits"] >= 4
    assert (project / ".green" / "data" / "field_run_1" / "agent_traits.parquet").exists()

    quality = payload(runner.invoke(app, ["--project-dir", str(project), "data", "quality", "field_run_1"]))
    assert quality["data"]["valid"] is True
    assert quality["data"]["n_respondents"] == 2

    estimate_plan = payload(runner.invoke(app, ["--project-dir", str(project), "plan", "estimate", "--data", "field_run_1", "--method", "mnl", "--name", "mnl_main"]))
    assert estimate_plan["data"]["plan"]["requires_user_approval"] is False
    assert estimate_plan["data"]["plan"]["estimates"]["response_rows"] == imported["data"]["data"]["n_response_rows"]
    hb_plan = payload(runner.invoke(app, ["--project-dir", str(project), "plan", "estimate", "--data", "field_run_1", "--method", "hb", "--name", "hb_main"]))
    assert hb_plan["data"]["plan"]["requires_user_approval"] is True
    assert hb_plan["data"]["plan"]["estimates"]["checkpoint_path"].endswith("checkpoint.json")

    dry_run = payload(runner.invoke(app, ["--project-dir", str(project), "estimate", "mnl", "--data", "field_run_1", "--name", "mnl_main", "--dry-run"]))
    assert dry_run["data"]["dry_run"] is True
    assert dry_run["data"]["method"] == "mnl-mle"
    diagnostic_dry_run = payload(runner.invoke(app, ["--project-dir", str(project), "estimate", "mnl", "--data", "field_run_1", "--name", "mnl_counts", "--method", "choice-counts", "--dry-run"]))
    assert diagnostic_dry_run["data"]["method"] == "choice-counts"
    hb_dry_run = payload(runner.invoke(app, ["--project-dir", str(project), "estimate", "hb", "--data", "field_run_1", "--name", "hb_main", "--iterations", "25", "--seed", "7", "--dry-run"]))
    assert hb_dry_run["data"]["method"] == "hb-mcmc"
    assert hb_dry_run["data"]["summary"]["checkpoint_path"].endswith("checkpoint.json")
    lc_dry_run = payload(runner.invoke(app, ["--project-dir", str(project), "estimate", "latent-class", "--data", "field_run_1", "--name", "lc_main", "--classes", "auto", "--covariates", "segment", "--iterations", "5", "--seed", "7", "--dry-run"]))
    assert lc_dry_run["data"]["method"] == "latent-class-mnl"
    assert lc_dry_run["data"]["summary"]["covariates"]["requested"] == ["segment"]

    model = payload(runner.invoke(app, ["--project-dir", str(project), "estimate", "mnl", "--data", "field_run_1", "--name", "mnl_main"]))
    assert model["data"]["model"]["method"] == "mnl-mle"
    assert model["data"]["diagnostics"]["log_likelihood"] is not None
    assert (project / ".green" / "models" / "mnl_main" / "coefficients.parquet").exists()
    hb_model = payload(runner.invoke(app, ["--project-dir", str(project), "estimate", "hb", "--data", "field_run_1", "--name", "hb_main", "--iterations", "25", "--seed", "7"]))
    assert hb_model["data"]["model"]["method"] == "hb-mcmc"
    assert hb_model["data"]["diagnostics"]["posterior_draws_recorded"] == 100
    assert hb_model["data"]["diagnostics"]["n_respondents"] == 2
    assert (project / ".green" / "models" / "hb_main" / "checkpoint.json").exists()
    assert (project / ".green" / "models" / "hb_main" / "respondent_coefficients.parquet").exists()
    lc_model = payload(runner.invoke(app, ["--project-dir", str(project), "estimate", "latent-class", "--data", "field_run_1", "--name", "lc_main", "--classes", "auto", "--covariates", "segment", "--iterations", "5", "--seed", "7"]))
    assert lc_model["data"]["model"]["method"] == "latent-class-mnl"
    assert lc_model["data"]["diagnostics"]["n_classes"] == 2
    assert lc_model["data"]["diagnostics"]["covariates"]["available_rows"] >= 1
    assert (project / ".green" / "models" / "lc_main" / "class_coefficients.parquet").exists()
    assert (project / ".green" / "models" / "lc_main" / "class_membership.parquet").exists()

    partworths = payload(runner.invoke(app, ["--project-dir", str(project), "report", "partworths", "mnl_main"]))
    assert partworths["data"]["partworths"]
    saved_partworths = payload(
        runner.invoke(
            app,
            [
                "--project-dir",
                str(project),
                "report",
                "save",
                "--name",
                "partworths_main",
                "--kind",
                "partworths",
                "--input",
                "mnl_main",
            ],
        )
    )
    assert saved_partworths["artifacts"]["report"].endswith("report.md")
    assert (project / ".green" / "reports" / "partworths_main" / "report.md").exists()

    importance = payload(runner.invoke(app, ["--project-dir", str(project), "report", "importance", "mnl_main"]))
    assert importance["data"]["importance"]

    segments = payload(runner.invoke(app, ["--project-dir", str(project), "report", "segments", "mnl_main", "--trait", "segment"]))
    segment_values = {row["trait_value"] for row in segments["data"]["segments"]}
    assert segment_values == {"budget", "performance"}
    assert all(row["partworths"] for row in segments["data"]["segments"])

    saved = payload(
        runner.invoke(
            app,
            [
                "--project-dir",
                str(project),
                "report",
                "save",
                "--name",
                "importance_main",
                "--kind",
                "importance",
                "--input",
                "mnl_main",
            ],
        )
    )
    assert saved["artifacts"]["report"].endswith("report.md")
    assert (project / ".green" / "reports" / "importance_main" / "report.md").exists()

    payload(runner.invoke(app, ["--project-dir", str(project), "market", "create", "main_market"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "market", "add-product", "main_market", "dell", "brand=Dell"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "market", "add-product", "main_market", "hp", "brand=HP"]))
    simulation = payload(runner.invoke(app, ["--project-dir", str(project), "market", "simulate", "mnl_main", "--market", "main_market"]))
    products = simulation["data"]["simulation"]["products"]
    assert len(products) == 2
    assert abs(sum(row["share"] for row in products) - 1.0) < 1e-9
    rfc = payload(runner.invoke(app, ["--project-dir", str(project), "market", "simulate", "mnl_main", "--market", "main_market", "--rule", "rfc", "--draws", "25", "--seed", "11"]))
    rfc_products = rfc["data"]["simulation"]["products"]
    assert rfc["data"]["simulation"]["draws"] == 25
    assert rfc["data"]["simulation"]["seed"] == 11
    assert sum(row["draw_count"] for row in rfc_products) == 25


def test_init_stores_description_and_warns_on_code_dir(tmp_path):
    project = tmp_path / "study"
    project.mkdir()
    (project / "app.py").write_text("print('existing code')\n")
    result = payload(runner.invoke(app, ["--project-dir", str(project), "init", "--description", "Pricing AI add-on"]))
    assert result["data"]["project"]["description"] == "Pricing AI add-on"
    assert any(w["code"] == "INIT_IN_CODE_DIR" for w in result["warnings"])


def test_project_describe_updates_description(tmp_path):
    project = tmp_path / "study"
    payload(runner.invoke(app, ["--project-dir", str(project), "init"]))
    described = payload(runner.invoke(app, ["--project-dir", str(project), "project", "describe", "Survey add-on study"]))
    assert described["data"]["project"]["description"] == "Survey add-on study"
    shown = payload(runner.invoke(app, ["--project-dir", str(project), "project", "show"]))
    assert shown["data"]["project"]["description"] == "Survey add-on study"


def test_dimension_set_ordered_flips_without_level_loss(tmp_path):
    project = tmp_path / "study"
    payload(runner.invoke(app, ["--project-dir", str(project), "init"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "dimension", "add", "grade", "--type", "categorical"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "level", "add", "grade", "low", "mid", "high"]))
    flipped = payload(runner.invoke(app, ["--project-dir", str(project), "dimension", "set-ordered", "grade"]))
    assert flipped["data"]["ordered"] is True
    # constraint add should now succeed
    payload(runner.invoke(app, ["--project-dir", str(project), "constraint", "add", "grade", "--monotone", "increasing"]))
    listed = payload(runner.invoke(app, ["--project-dir", str(project), "level", "list", "grade"]))
    assert listed["data"]["levels"] == ["low", "mid", "high"]


def test_constraint_tolerance_ignores_numerical_noise(tmp_path):
    from green.analysis import constraint_diagnostics
    coefs = [
        {"dimension": "price", "level": 100, "estimate": 1e-14},
        {"dimension": "price", "level": 200, "estimate": -2e-14},
        {"dimension": "price", "level": 300, "estimate": 5e-14},
    ]
    diagnostics = constraint_diagnostics(coefs, {"price": {"kind": "decreasing"}}, {"price": {"type": "continuous"}})
    assert diagnostics[0]["valid"] is True
    assert diagnostics[0]["violations"] == []


def test_agent_add_batch_bulk_loads_panel(tmp_path):
    project = tmp_path / "study"
    payload(runner.invoke(app, ["--project-dir", str(project), "init"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "agent-list", "create", "panel"]))
    batch_path = project / "agents.json"
    batch_path.write_text(json.dumps([
        {"persona": "alice", "traits": {"segment": "a"}},
        {"persona": "bob", "traits": {"segment": "b"}},
        {"persona": "carol", "traits": {"segment": "c"}},
    ]))
    result = payload(runner.invoke(app, ["--project-dir", str(project), "agent", "add-batch", "panel", "--from-json", str(batch_path)]))
    assert result["data"]["n_added"] == 3
    shown = payload(runner.invoke(app, ["--project-dir", str(project), "agent-list", "show", "panel"]))
    assert len(shown["data"]["agent_list"]["agents"]) == 3


def test_field_build_threads_description_and_labels_into_survey(tmp_path):
    project = tmp_path / "study"
    payload(runner.invoke(app, ["--project-dir", str(project), "init", "--description", "custom study focus"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "dimension", "add", "brand", "--type", "categorical", "--label", "Manufacturer"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "level", "add", "brand", "d", "h"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "level", "label", "brand", "d", "Dell Computers"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "level", "label", "brand", "h", "HP Inc."]))
    payload(runner.invoke(app, ["--project-dir", str(project), "design", "generate", "--name", "main", "--method", "full-factorial", "--tasks-per-respondent", "4", "--alternatives", "2", "--versions", "1", "--seed", "42"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "field", "build", "--design", "main", "--job-name", "main", "--output-dir", str(project / "green_jobs/main")]))
    from edsl import Survey
    survey = Survey.git.load(project / "green_jobs/main/survey.ep")
    serialized = json.dumps(survey.to_dict())
    assert "custom study focus" in serialized
    assert "laptop" not in serialized
    assert "Manufacturer" in serialized
    assert "Dell Computers" in serialized


def test_simulate_market_interpolates_continuous_off_grid():
    # Coefficients: categorical brand, continuous price at 1,2,3 (linear in price).
    coeffs = {
        "coefficients": [
            {"dimension": "brand", "level": "Dell", "estimate": 0.5},
            {"dimension": "brand", "level": "HP", "estimate": 0.0},
            {"dimension": "price", "level": 1.0, "estimate": 2.0},
            {"dimension": "price", "level": 2.0, "estimate": 1.0},
            {"dimension": "price", "level": 3.0, "estimate": 0.0},
            # interaction: brand × price at each grid point
            {"dimension": "brand:price", "level": "Dell|1.0", "estimate": 0.4},
            {"dimension": "brand:price", "level": "Dell|2.0", "estimate": 0.2},
            {"dimension": "brand:price", "level": "Dell|3.0", "estimate": 0.0},
        ]
    }
    market = {"products": {"dell_mid": {"brand": "Dell", "price": 1.5}}}
    dimensions = {
        "brand": {"type": "categorical"},
        "price": {"type": "continuous"},
    }
    # Without dimensions: main-price and interaction lookups miss → utility = 0.5 (brand only)
    result_without = simulate_market(coeffs, market)
    util_without = next(r["utility"] for r in result_without["products"] if r["product"] == "dell_mid")
    assert abs(util_without - 0.5) < 1e-9
    # With dimensions: price interpolates to 1.5 (midway between 2.0 and 1.0 → 1.5);
    # brand:price interaction at 1.5 interpolates to 0.3 (midway between 0.4 and 0.2)
    result_with = simulate_market(coeffs, market, dimensions=dimensions)
    util_with = next(r["utility"] for r in result_with["products"] if r["product"] == "dell_mid")
    assert abs(util_with - (0.5 + 1.5 + 0.3)) < 1e-9


def test_design_generate_honors_tasks_per_respondent_subsample(tmp_path):
    project = tmp_path / "study"
    payload(runner.invoke(app, ["--project-dir", str(project), "init"]))
    # 3 × 3 × 2 = 18 combos, 3 alts → full-factorial needs 6 tasks.
    payload(runner.invoke(app, ["--project-dir", str(project), "dimension", "add", "brand", "--type", "categorical"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "level", "add", "brand", "a", "b", "c"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "dimension", "add", "size", "--type", "categorical"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "level", "add", "size", "s", "m", "l"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "dimension", "add", "mode", "--type", "categorical"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "level", "add", "mode", "on", "off"]))
    # Ask for only 3 tasks — should subsample.
    result = payload(runner.invoke(app, ["--project-dir", str(project), "design", "generate", "--name", "m", "--method", "full-factorial", "--tasks-per-respondent", "3", "--alternatives", "3", "--versions", "1", "--seed", "42"]))
    assert result["data"]["design"]["params"]["actual_tasks_per_respondent"] == 3
    assert result["data"]["design"]["params"]["full_factorial_tasks"] == 6
    assert any(w["code"] == "TASKS_SUBSAMPLED" for w in result["warnings"])


def test_agent_add_auto_generates_short_id(tmp_path):
    project = tmp_path / "study"
    payload(runner.invoke(app, ["--project-dir", str(project), "init"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "agent-list", "create", "panel"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "agent", "add", "panel", "--persona", "A long persona description"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "agent", "add", "panel", "--persona", "Another persona"]))
    shown = payload(runner.invoke(app, ["--project-dir", str(project), "agent-list", "show", "panel"]))
    ids = [a["id"] for a in shown["data"]["agent_list"]["agents"]]
    assert ids == ["r001", "r002"]
    personas = [a["persona"] for a in shown["data"]["agent_list"]["agents"]]
    assert "A long persona description" in personas
    for a in shown["data"]["agent_list"]["agents"]:
        assert "persona" not in a["traits"]  # no duplication


def test_segments_report_uses_mnl_by_default(tmp_path):
    project = tmp_path / "study"
    payload(runner.invoke(app, ["--project-dir", str(project), "init"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "dimension", "add", "brand", "--type", "categorical"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "level", "add", "brand", "Dell", "HP"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "design", "generate", "--name", "m", "--method", "full-factorial", "--tasks-per-respondent", "4", "--alternatives", "2", "--versions", "1", "--seed", "42"]))
    # Craft an edsl-style envelope with agents carrying traits.
    design_rows = read_table_payload(project / ".green" / "designs" / "m" / "design.parquet")["rows"]
    agents = [
        {"id": "r001", "persona": "Persona A", "traits": {"segment": "x"}},
        {"id": "r002", "persona": "Persona B", "traits": {"segment": "y"}},
    ]
    responses = []
    for agent in agents:
        for row in design_rows:
            responses.append({
                "respondent_id": agent["id"],
                "version": row["version"],
                "task_id": row["task_id"],
                "alternative_id": row["alternative_id"],
                "choice": (row["alternative_id"] == 1 and agent["id"] == "r001") or (row["alternative_id"] == 2 and agent["id"] == "r002"),
            })
    envelope = {
        "design_name": "m",
        "design_hash": payload(runner.invoke(app, ["--project-dir", str(project), "show", "m"]))["data"]["entity"]["matches"][0]["value"]["artifact_hash"],
        "agents": agents,
        "responses": responses,
    }
    results_path = project / "edsl_results.json"
    results_path.write_text(json.dumps(envelope))
    payload(runner.invoke(app, ["--project-dir", str(project), "data", "import-edsl", str(results_path), "--design", "m", "--name", "real"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "estimate", "mnl", "--data", "real", "--name", "mnl"]))
    result = payload(runner.invoke(app, ["--project-dir", str(project), "report", "segments", "mnl", "--trait", "segment"]))
    assert result["data"]["method"] == "mnl"
    for seg in result["data"]["segments"]:
        assert seg["method"] == "mnl"
    # Also verify choice-counts mode still works
    cc = payload(runner.invoke(app, ["--project-dir", str(project), "report", "segments", "mnl", "--trait", "segment", "--method", "choice-counts"]))
    assert cc["data"]["method"] == "choice-counts"


def test_field_build_formats_usd_with_dollar_sign(tmp_path):
    project = tmp_path / "study"
    payload(runner.invoke(app, ["--project-dir", str(project), "init", "--description", "pricing"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "dimension", "add", "price", "--type", "continuous", "--range", "1:5", "--unit", "USD", "--grid-count", "3", "--label", "Price"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "dimension", "add", "brand", "--type", "categorical"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "level", "add", "brand", "a", "b"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "design", "generate", "--name", "m", "--method", "full-factorial", "--tasks-per-respondent", "4", "--alternatives", "2", "--versions", "1", "--seed", "42"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "field", "build", "--design", "m", "--job-name", "m", "--output-dir", str(project / "green_jobs/m")]))
    mapping = json.loads((project / "green_jobs/m/question-map.json").read_text())
    labels = [option["label"] for task in mapping.values() for option in task["options"]]
    assert set(labels) == {"A", "B"}
    from edsl import Survey
    survey = Survey.git.load(project / "green_jobs/m/survey.ep")
    assert any("$3.00" in question.question_text for question in survey.questions)


def test_plan_field_returns_runtime_range(tmp_path):
    project = tmp_path / "study"
    payload(runner.invoke(app, ["--project-dir", str(project), "init"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "dimension", "add", "brand", "--type", "categorical"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "level", "add", "brand", "Dell", "HP"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "design", "generate", "--name", "main", "--method", "full-factorial", "--tasks-per-respondent", "4", "--alternatives", "2", "--versions", "1", "--seed", "42"]))
    plan = payload(runner.invoke(app, ["--project-dir", str(project), "plan", "field", "--design", "main", "--job-name", "main"]))
    runtime = plan["data"]["plan"]["estimates"]["runtime_seconds"]
    assert "lower" in runtime and "upper" in runtime
    assert runtime["lower"] < runtime["upper"]


def test_maxdiff_native_ep_vertical_slice(tmp_path):
    project = tmp_path / "maxdiff"
    payload(runner.invoke(app, ["--project-dir", str(project), "init", "--type", "maxdiff", "--description", "roadmap priorities"]))
    added = payload(runner.invoke(app, ["--project-dir", str(project), "item", "add", "priorities", "speed", "security", "ease", "support", "price", "--label", "speed=Fast performance", "--label", "ease=Ease of use"]))
    assert len(added["data"]["items"]) == 5
    assert payload(runner.invoke(app, ["--project-dir", str(project), "validate"]))["data"]["valid"] is True

    generated = payload(runner.invoke(app, ["--project-dir", str(project), "design", "generate", "--name", "main", "--method", "balanced", "--tasks-per-respondent", "8", "--alternatives", "4", "--versions", "2", "--seed", "42"]))
    balance = generated["data"]["identifiability"]["balance"]
    assert balance["valid"] is True
    assert balance["exposure_range"][1] - balance["exposure_range"][0] <= 1
    assert generated["data"]["design"]["schema"] == "maxdiff-design-v1"

    built = payload(runner.invoke(app, ["--project-dir", str(project), "field", "build", "--design", "main", "--job-name", "main", "--output-dir", str(project / "green_jobs/main")]))
    assert built["data"]["manifest"]["handoff"]["protocol"] == "green-edsl-handoff-v2"
    from edsl import Jobs, Survey
    survey = Survey.git.load(project / "green_jobs/main/survey.ep")
    assert len(survey.questions) == 32
    assert "{{ best_v1_t1.answer }}" in survey.questions[1].question_text
    assert isinstance(Jobs.git.load(project / "green_jobs/main/jobs.ep"), Jobs)

    mapping = json.loads((project / "green_jobs/main/question-map.json").read_text())
    answers = {}
    for task in mapping.values():
        answers[task["best_question"]] = task["options"][0]["label"]
        answers[task["worst_question"]] = task["options"][-1]["label"]
    write_results_ep(project / "green_jobs/main/results.ep", {"r001": answers, "r002": answers})
    imported = payload(runner.invoke(app, ["--project-dir", str(project), "data", "import-edsl", "green_jobs/main/results.ep", "--design", "main", "--job-name", "main", "--name", "field_run"]))
    assert imported["data"]["data"]["source_format"] == "results.ep"
    quality = payload(runner.invoke(app, ["--project-dir", str(project), "data", "quality", "field_run"]))
    assert quality["data"]["valid"] is True
    assert quality["data"]["n_choice_rows"] == 64

    estimated = payload(runner.invoke(app, ["--project-dir", str(project), "estimate", "mnl", "--data", "field_run", "--name", "maxdiff_mnl"]))
    assert estimated["data"]["model"]["method"] == "maxdiff-paired-mnl"
    assert estimated["data"]["diagnostics"]["converged"] is True
    report = payload(runner.invoke(app, ["--project-dir", str(project), "report", "maxdiff", "maxdiff_mnl"]))
    assert [row["rank"] for row in report["data"]["ranking"]] == [1, 2, 3, 4, 5]
    assert all(row["standard_error"] >= 0 for row in report["data"]["ranking"])
    assert all("count_score" in row for row in report["data"]["ranking"])
    assert sum(row["preference_share"] for row in report["data"]["ranking"]) == pytest.approx(1.0)
    assert all(row["best_minus_worst"] == row["best"] - row["worst"] for row in report["data"]["ranking"])
    assert all(1 <= row["rank_interval"][0] <= row["rank_interval"][1] <= 5 for row in report["data"]["ranking"])
    assert sum(row["probability_best"] for row in report["data"]["ranking"]) == pytest.approx(1.0)
    assert len(report["data"]["contrasts"]) == 10
    assert all(0 <= row["probability_left_higher"] <= 1 for row in report["data"]["contrasts"])
    hb = payload(runner.invoke(app, ["--project-dir", str(project), "estimate", "hb", "--data", "field_run", "--name", "maxdiff_hb", "--iterations", "5", "--seed", "3"]))
    assert hb["data"]["model"]["method"] == "maxdiff-hb-mcmc"
    assert hb["data"]["diagnostics"]["posterior_draws_recorded"] == 20
    assert hb["data"]["diagnostics"]["n_respondents"] == 2
    classes = payload(runner.invoke(app, ["--project-dir", str(project), "estimate", "latent-class", "--data", "field_run", "--name", "maxdiff_classes", "--classes", "2", "--iterations", "10", "--seed", "3"]))
    assert classes["data"]["model"]["method"] == "maxdiff-latent-class"
    assert classes["data"]["diagnostics"]["n_classes"] == 2

    answers[mapping["maxdiff_v1_t1"]["worst_question"]] = mapping["maxdiff_v1_t1"]["options"][0]["label"]
    write_results_ep(project / "green_jobs/main/results-invalid.ep", {"r001": answers, "r002": answers})
    payload(runner.invoke(app, ["--project-dir", str(project), "data", "import-edsl", "green_jobs/main/results-invalid.ep", "--design", "main", "--job-name", "main", "--name", "field_invalid"]))
    invalid = payload(runner.invoke(app, ["--project-dir", str(project), "data", "quality", "field_invalid"]))
    assert invalid["data"]["valid"] is False
    planned = payload(runner.invoke(app, ["--project-dir", str(project), "plan", "estimate", "--data", "field_invalid", "--method", "mnl", "--name", "maxdiff_drop_plan", "--missing-choice-policy", "drop-task"]))
    assert planned["data"]["plan"]["inputs"]["missing_choice_policy"] == "drop-task"
    dropped = payload(runner.invoke(app, ["--project-dir", str(project), "estimate", "mnl", "--data", "field_invalid", "--name", "maxdiff_drop", "--missing-choice-policy", "drop-task"]))
    assert dropped["data"]["diagnostics"]["coverage"]["tasks_excluded"] == 2
    saved = payload(runner.invoke(app, ["--project-dir", str(project), "report", "save", "--name", "maxdiff_decision", "--kind", "maxdiff", "--input", "maxdiff_drop"]))
    assert Path(saved["artifacts"]["plot"]).exists()
    assert Path(saved["artifacts"]["html"]).exists()
    assert "95% confidence intervals" in Path(saved["artifacts"]["plot"]).read_text()
    assert payload(runner.invoke(app, ["--project-dir", str(project), "next"]))["data"]["phase"] == "verification-ready"


def test_bayesian_d_optimal_design_is_reproducible_and_reports_efficiency(tmp_path):
    def build(project: Path, name: str):
        payload(runner.invoke(app, ["--project-dir", str(project), "init", "--type", "generic-conjoint"]))
        payload(runner.invoke(app, ["--project-dir", str(project), "dimension", "add", "brand", "--type", "categorical"]))
        payload(runner.invoke(app, ["--project-dir", str(project), "level", "add", "brand", "a", "b", "c"]))
        payload(runner.invoke(app, ["--project-dir", str(project), "dimension", "add", "tier", "--type", "categorical"]))
        payload(runner.invoke(app, ["--project-dir", str(project), "level", "add", "tier", "basic", "plus", "pro"]))
        return payload(runner.invoke(app, ["--project-dir", str(project), "design", "generate", "--name", name, "--method", "bayesian-d-optimal", "--tasks-per-respondent", "8", "--alternatives", "3", "--versions", "1", "--seed", "77"]))

    first_project = tmp_path / "first"
    second_project = tmp_path / "second"
    first = build(first_project, "optimal")
    second = build(second_project, "optimal")
    assert first["data"]["identifiability"]["identifiable"] is True
    optimality = first["data"]["design"]["optimality"]
    assert optimality["criterion"] == "mean-log-determinant"
    assert optimality["parameters"] == 4
    assert optimality["selected_sets"] == 8
    assert optimality["d_error"] > 0
    assert read_table_payload(first_project / ".green/designs/optimal/design.parquet") == read_table_payload(second_project / ".green/designs/optimal/design.parquet")


def test_bayesian_d_optimal_accepts_prior_file_and_rejects_unknown_terms(tmp_path):
    project = tmp_path / "prior"
    payload(runner.invoke(app, ["--project-dir", str(project), "init", "--type", "generic-conjoint"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "dimension", "add", "brand", "--type", "categorical"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "level", "add", "brand", "a", "b", "c"]))
    priors = tmp_path / "priors.json"
    priors.write_text(json.dumps({"brand=b": {"mean": 0.4, "sd": 0.2}, "brand=c": -0.3}))
    result = payload(runner.invoke(app, ["--project-dir", str(project), "design", "generate", "--name", "informed", "--method", "bayesian-d-optimal", "--tasks-per-respondent", "4", "--alternatives", "2", "--versions", "1", "--seed", "9", "--priors", str(priors)]))
    assert result["data"]["design"]["optimality"]["prior"]["draws"] == 32
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"unknown=term": 1.0}))
    failed = runner.invoke(app, ["--project-dir", str(project), "design", "generate", "--name", "bad", "--method", "bayesian-d-optimal", "--tasks-per-respondent", "4", "--alternatives", "2", "--versions", "1", "--seed", "9", "--priors", str(bad)])
    assert failed.exit_code == 1
    assert json.loads(failed.output)["errors"][0]["code"] == "INVALID_INPUT"


def test_defaults_config_precedence_and_agent_list_import(tmp_path):
    shown = payload(runner.invoke(app, ["defaults", "show"]))
    assert shown["data"]["defaults"]["design.method"] == "bayesian-d-optimal"
    explained = payload(runner.invoke(app, ["defaults", "explain", "design.method"]))
    assert "Fisher information" in explained["data"]["reason"]

    project = tmp_path / "configured"
    payload(runner.invoke(app, ["--project-dir", str(project), "init", "--type", "generic-conjoint"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "dimension", "add", "brand", "--type", "categorical"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "level", "add", "brand", "a", "b", "c"]))
    config = tmp_path / "green.yaml"
    config.write_text("commands:\n  design:\n    generate:\n      name: configured\n      method: full-factorial\n      tasks_per_respondent: 2\n      alternatives: 2\n      versions: 1\n      seed: 88\n")
    configured = payload(runner.invoke(app, ["--config", str(config), "--project-dir", str(project), "design", "generate", "--seed", "99"]))
    assert configured["data"]["design"]["method"] == "full-factorial"
    assert configured["data"]["design"]["seed"] == 99

    agents = tmp_path / "agents.json"
    agents.write_text(json.dumps([{"id": "buyer_a", "persona": "A careful buyer", "traits": {"segment": "careful"}}, {"persona": "A fast-moving buyer", "traits": {"segment": "speed"}}]))
    imported = payload(runner.invoke(app, ["--project-dir", str(project), "agent-list", "import", "panel", "--from-json", str(agents)]))
    assert imported["data"]["n_imported"] == 2
    assert [row["id"] for row in imported["data"]["agent_list"]["agents"]] == ["buyer_a", "r002"]


def test_gabor_granger_native_fielding_import_and_saved_report(tmp_path, monkeypatch):
    project = tmp_path / "pricing"
    initialized = payload(runner.invoke(app, ["--project-dir", str(project), "init", "--type", "gabor-granger", "--description", "Dinner for a two-person household"]))
    assert initialized["next_steps"][0]["argv"][3:5] == ["product", "describe"]
    assert "&&" not in initialized["next_steps"][0]["argv"]
    payload(runner.invoke(app, ["--project-dir", str(project), "product", "describe", "box", "--description", "Meal box with three dinners", "--unit", "USD"]))
    shown = payload(runner.invoke(app, ["--project-dir", str(project), "product", "show"]))
    assert shown["data"]["product"]["description"] == "Meal box with three dinners"
    assert shown["next_steps"][0]["argv"][3:5] == ["price-point", "add"]
    payload(runner.invoke(app, ["--project-dir", str(project), "price-point", "add", "20", "30", "40"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "agent-list", "create", "panel"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "agent", "add", "panel", "--persona", "Shopper"]))
    monkeypatch.chdir(project)
    built = payload(runner.invoke(app, ["--project-dir", str(project), "field", "build", "--job-name", "pricing", "--agent-list", "panel"]))
    assert built["data"]["manifest"]["design"]["name"] is None
    assert built["artifacts"]["jobs"] == str(project / "jobs.ep")
    assert (project / "jobs.ep").exists()
    assert not (project / "green_jobs").exists()
    assert built["data"]["manifest"]["handoff"]["inspect"]["argv"] == ["ep", "inspect", "jobs.ep"]
    from edsl import Survey
    survey = Survey.git.load(project / "survey.ep")
    question_text = survey.questions[0].question_text
    assert "Product: box" in question_text
    assert "Description: Meal box with three dinners" in question_text
    assert "Study context: Dinner for a two-person household" in question_text
    assert "price of $20" in question_text
    csv_path = tmp_path / "responses.csv"
    csv_path.write_text("respondent_id,price,purchase\nr1,20,yes\nr1,30,yes\nr1,40,no\nr2,20,yes\nr2,30,no\nr2,40,no\n")
    payload(runner.invoke(app, ["--project-dir", str(project), "data", "import-gg", str(csv_path), "--name", "observed"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "data", "quality", "observed"]))
    report = payload(runner.invoke(app, ["--project-dir", str(project), "report", "save", "--name", "decision", "--kind", "gabor-granger", "--input", "observed"]))
    assert report["data"]["data"]["acceptable_price"] == 30
    inventory = payload(runner.invoke(app, ["--project-dir", str(project), "report", "list"]))
    assert inventory["data"]["valid"] is True


def test_van_westendorp_fielding_exposes_product_context_and_currency(tmp_path, monkeypatch):
    project = tmp_path / "price_meter"
    payload(runner.invoke(app, ["--project-dir", str(project), "init", "--type", "van-westendorp", "--description", "Weekly pricing for two-person households"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "product", "describe", "weekly_box", "--description", "Three dinners serving two people", "--unit", "USD"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "agent-list", "create", "panel"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "agent", "add", "panel", "--id", "budget_parent", "--persona", "Budget-conscious parent", "--trait", "price_sensitivity=high"]))
    monkeypatch.chdir(project)
    built = payload(runner.invoke(app, ["--project-dir", str(project), "field", "build", "--job-name", "pricing", "--agent-list", "panel"]))
    assert built["data"]["manifest"]["handoff"]["inspect"]["argv"] == ["ep", "inspect", "jobs.ep"]
    from edsl import Survey
    survey = Survey.git.load(project / "survey.ep")
    assert [question.question_name for question in survey.questions] == ["too_cheap", "bargain", "expensive", "too_expensive"]
    for question in survey.questions:
        assert "Product: weekly box" in question.question_text
        assert "Description: Three dinners serving two people" in question.question_text
        assert "Study context: Weekly pricing for two-person households" in question.question_text
        assert "Enter a price in USD." in question.question_text
    responses = tmp_path / "vw.csv"
    responses.write_text("respondent_id,too_cheap,bargain,expensive,too_expensive\nr1,10,20,35,50\nr2,15,25,40,60\n")
    payload(runner.invoke(app, ["--project-dir", str(project), "data", "import-vw", str(responses), "--name", "observed"]))
    quality = payload(runner.invoke(app, ["--project-dir", str(project), "data", "quality", "observed"]))
    assert quality["data"]["inversions"] == 0
    assert quality["data"]["inversion_rate"] == 0
    report = payload(runner.invoke(app, ["--project-dir", str(project), "report", "save", "--name", "price_window", "--kind", "van-westendorp", "--input", "observed"]))
    curves = report["data"]["data"]["curves"]
    assert len(curves) == 8
    assert set(curves[0]) == {"price", "too_cheap", "bargain", "expensive", "too_expensive"}
    plot = Path(report["artifacts"]["plot"]).read_text()
    assert "Van Westendorp price sensitivity meter" in plot
    assert "Too cheap" in plot
    assert "Too expensive" in plot
    assert "PMC $" in plot
    assert "PME $" in plot


def test_kano_requires_and_fields_explicit_product_and_feature_context(tmp_path, monkeypatch):
    project = tmp_path / "kano"
    initialized = payload(runner.invoke(app, ["--project-dir", str(project), "init", "--type", "kano", "--description", "Feature priorities for a writing app"]))
    assert initialized["next_steps"][0]["argv"][3:5] == ["product", "describe"]
    payload(runner.invoke(app, ["--project-dir", str(project), "product", "describe", "writing_app", "--description", "Collaborative notes across phone and desktop"]))
    product_ready = payload(runner.invoke(app, ["--project-dir", str(project), "next"]))
    assert product_ready["data"]["action"]["argv"][3:5] == ["feature", "add"]
    payload(runner.invoke(app, ["--project-dir", str(project), "feature", "add", "offline", "--label", "Offline mode", "--description", "Edit without internet and sync later"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "agent-list", "create", "panel"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "agent", "add", "panel", "--id", "writer", "--persona", "Traveling writer"]))
    monkeypatch.chdir(project)
    payload(runner.invoke(app, ["--project-dir", str(project), "field", "build", "--job-name", "features", "--agent-list", "panel"]))
    from edsl import Survey
    survey = Survey.git.load(project / "survey.ep")
    assert [question.question_name for question in survey.questions] == ["kano_offline_functional", "kano_offline_dysfunctional"]
    for question in survey.questions:
        assert "Product: writing app" in question.question_text
        assert "Description: Collaborative notes across phone and desktop" in question.question_text
        assert "Feature: Offline mode" in question.question_text
        assert "Feature description: Edit without internet and sync later" in question.question_text


def test_turf_fields_project_context_and_item_labels(tmp_path, monkeypatch):
    project = tmp_path / "turf"
    payload(runner.invoke(app, ["--project-dir", str(project), "init", "--type", "turf", "--description", "Channels accepted for delivery updates"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "item", "add", "channels", "email", "sms", "--label", "email=Email delivery updates", "--label", "sms=SMS text delivery updates"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "agent-list", "create", "panel"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "agent", "add", "panel", "--id", "customer", "--persona", "Subscription customer"]))
    monkeypatch.chdir(project)
    payload(runner.invoke(app, ["--project-dir", str(project), "field", "build", "--job-name", "reach", "--agent-list", "panel"]))
    from edsl import Survey
    survey = Survey.git.load(project / "survey.ep")
    texts = {question.question_name: question.question_text for question in survey.questions}
    assert "Study context: Channels accepted for delivery updates" in texts["turf_email"]
    assert "Option: Email delivery updates" in texts["turf_email"]
    assert "Option: SMS text delivery updates" in texts["turf_sms"]
    responses = tmp_path / "turf.csv"
    responses.write_text("respondent_id,item_id,selected\nr1,email,true\nr1,sms,false\nr2,email,false\nr2,sms,true\n")
    payload(runner.invoke(app, ["--project-dir", str(project), "data", "import-turf", str(responses), "--name", "observed"]))
    payload(runner.invoke(app, ["--project-dir", str(project), "data", "quality", "observed"]))
    saved = payload(runner.invoke(app, ["--project-dir", str(project), "report", "save", "--name", "reach", "--kind", "turf", "--input", "observed", "--max-items", "1"]))
    assert saved["data"]["data"]["max_items"] == 1
    assert all(row["size"] == 1 for row in saved["data"]["data"]["solutions"])
