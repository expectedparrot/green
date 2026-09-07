import json

import pytest
from typer.testing import CliRunner

from green.cli import app
from green.store import file_hash
from green.schemas import read_table_payload


@pytest.fixture
def native_study(tmp_path):
    from edsl import Agent, Model, Results, Scenario, Survey
    from edsl.results import Result

    runner = CliRunner()
    project = tmp_path / "study"

    def command(*args):
        result = runner.invoke(app, ["--project-dir", str(project), *map(str, args)])
        assert result.exit_code == 0, result.output
        return json.loads(result.output)

    command("init", project, "--type", "generic-conjoint")
    command("dimension", "add", "chores", "--type", "categorical")
    command("level", "add", "chores", "tidy", "dishes", "laundry")
    command("option", "none", "--enable")
    command(
        "design",
        "generate",
        "--name",
        "main",
        "--method",
        "bayesian-d-optimal",
        "--tasks-per-respondent",
        "2",
        "--alternatives",
        "3",
        "--versions",
        "2",
        "--seed",
        "42",
    )
    command(
        "field",
        "build",
        "--design",
        "main",
        "--job-name",
        "main",
        "--output-dir",
        project / "jobs",
    )
    mapping = json.loads((project / "jobs/question-map.json").read_text())
    assigned = [name for name, task in mapping.items() if task["version"] == 1]
    unassigned = [name for name, task in mapping.items() if task["version"] == 2]
    answers = {name: mapping[name]["options"][0]["label"] for name in assigned}
    ledger = {
        "design_hash": file_hash(project / ".green/designs/main/design.parquet"),
        "assignments": {"r1": [[1, mapping[name]["task_id"]] for name in assigned]},
    }

    def save(answers_by_person, ledger_payload):
        path = project / "results.ep"
        Results(
            survey=Survey.git.load(project / "jobs/survey.ep"),
            data=[
                Result(
                    agent=Agent(name=rid),
                    scenario=Scenario({}),
                    model=Model("test"),
                    iteration=0,
                    answer=answer,
                )
                for rid, answer in answers_by_person.items()
            ],
        ).git.save(path)
        (project / "assignments.json").write_text(json.dumps(ledger_payload))
        return path

    return (
        project,
        command,
        runner,
        mapping,
        assigned,
        unassigned,
        answers,
        ledger,
        save,
    )


@pytest.mark.parametrize(
    "case,issue",
    [
        ("complete", None),
        ("missing", "TASK_CHOICE_COUNT_INVALID"),
        ("unexpected", "TASK_NOT_ASSIGNED"),
        ("unknown_respondent", "TASK_NOT_ASSIGNED"),
        ("absent_respondent", "TASK_MISSING"),
    ],
)
def test_native_assignment_import_keeps_missing_and_unexpected_answers(
    native_study, case, issue
):
    project, command, _, mapping, assigned, unassigned, answers, ledger, save = (
        native_study
    )
    if case == "missing":
        answers.pop(assigned[0])
    if case == "unexpected":
        answers[unassigned[0]] = mapping[unassigned[0]]["options"][0]["label"]
    people = {"r1": answers}
    if case == "unknown_respondent":
        people["unknown"] = dict(answers)
    if case == "absent_respondent":
        ledger["assignments"]["absent"] = ledger["assignments"]["r1"]
    path = save(people, ledger)
    imported = command(
        "data",
        "import-edsl",
        path,
        "--design",
        "main",
        "--job-name",
        "main",
        "--assignments",
        "assignments.json",
        "--name",
        "observed",
    )
    quality = command("data", "quality", "observed")["data"]
    if issue is None:
        assert quality["valid"]
        assert quality["counts"]["tasks_expected"] == 2
        assert quality["counts"]["rows"] == 8
    else:
        assert not quality["valid"]
        assert issue in {row["code"] for row in quality["blocking_issues"]}
    assert imported["data"]["data"]["assignment_source_hash"] == file_hash(
        project / "assignments.json"
    )
    assert (
        json.loads(
            (project / ".green/data/observed/assignments-source.json").read_text()
        )
        == ledger
    )
    if case == "unexpected":
        rows = read_table_payload(project / ".green/data/observed/responses.parquet")[
            "responses"
        ]
        assert any(row["version"] == 2 and row["choice"] for row in rows)


@pytest.mark.parametrize("defect", ["hash", "task", "empty"])
def test_invalid_assignment_ledger_fails_before_writing_data(native_study, defect):
    project, _, runner, _, _, _, answers, ledger, save = native_study
    if defect == "hash":
        ledger["design_hash"] = "sha256:wrong"
    elif defect == "task":
        ledger["assignments"]["r1"] = [[999, 999]]
    else:
        ledger["assignments"] = {}
    save({"r1": answers}, ledger)
    result = runner.invoke(
        app,
        [
            "--project-dir",
            str(project),
            "data",
            "import-edsl",
            "results.ep",
            "--design",
            "main",
            "--assignments",
            "assignments.json",
            "--name",
            "bad",
        ],
    )
    assert result.exit_code != 0
    assert not (project / ".green/data/bad").exists()
