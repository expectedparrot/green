from __future__ import annotations

from collections import defaultdict
from importlib import resources
import json
import hashlib
import struct
import shutil

import numpy as np
import pytest
from typer.testing import CliRunner

from green.cli import app
from green.errors import InvalidInput
from green.manual import (
    SEED,
    build_manual,
    setup_commands,
    synthetic_responses,
    synthetic_utility,
    tex_escape,
)
from green.store import Store, file_hash
from green.schemas import read_table_payload
from green.fielding import load_results
from green.study_spec import validate_spec


def small_design():
    rows = []
    for version in (1, 2):
        for task in (1, 2):
            for alternative in (1, 2, 3, 4):
                rows.append(
                    {
                        "version": version,
                        "task_id": task,
                        "alternative_id": alternative,
                        "is_none": alternative == 4,
                        "chores": "tidy",
                        "reliability": "95_percent",
                        "preparation": "10_minutes",
                        "remote_help": "never",
                        "home_setup": "standard",
                        "monthly_price": 499,
                    }
                )
    return {"rows": rows}


def test_synthetic_generator_is_deterministic_complete_and_balanced():
    source, truth = synthetic_responses(small_design(), 24)
    assert (source, truth) == synthetic_responses(small_design(), 24)
    assert source != synthetic_responses(small_design(), 24, SEED + 1)[0]
    assert source["synthetic"] and source["seed"] == SEED
    assert len(source["responses"]) == 24 * 2 * 4
    assert all(person["price"] < 0 for person in truth)
    assert synthetic_utility({"is_none": True}, truth[0]) == 0
    choices = defaultdict(list)
    for row in source["responses"]:
        choices[row["respondent_id"], row["version"], row["task_id"]].append(row)
    assert all(
        len(rows) == 4 and sum(row["choice"] for row in rows) == 1
        for rows in choices.values()
    )
    for version in (1, 2):
        segments = [
            p["segment"]
            for p in truth
            if source["assignments"][p["respondent_id"]][0][0] == version
        ]
        assert (
            segments.count("privacy_sensitive")
            == segments.count("convenience_seeking")
            == 6
        )
    with pytest.raises(InvalidInput):
        synthetic_responses(small_design(), 23)


def test_packaged_spec_and_source_export(tmp_path):
    runner = CliRunner()
    output = tmp_path / "book"
    result = runner.invoke(
        app, ["docs", "manual", "--output-dir", str(output), "--sources-only"]
    )
    assert result.exit_code == 0, result.output
    envelope = json.loads(result.output)
    assert envelope["schema_version"] == "1.0"
    assert envelope["data"]["example_executed"] is False
    assert envelope["warnings"][0]["code"] == "SYNTHETIC_TEACHING_EXAMPLE"
    assert not (output / "results.json").exists()
    assert not (output / "study").exists()
    assert (output / "manual.tex").exists()
    manifest = json.loads((output / "build-manifest.json").read_text())
    assert manifest["files"]["housekeeper.json"] == file_hash(
        output / "housekeeper.json"
    )
    spec = json.loads((output / "housekeeper.json").read_text())
    assert "FICTIONAL" in spec["description"]
    assert len(spec["dimensions"]) == 6 and spec["option_none"]
    validation = runner.invoke(
        app, ["study", "validate", str(output / "housekeeper.json")]
    )
    assert validation.exit_code == 0, validation.output
    before = (output / "manual.tex").read_bytes()
    duplicate = runner.invoke(
        app, ["docs", "manual", "--output-dir", str(output), "--sources-only"]
    )
    assert duplicate.exit_code != 0
    assert (output / "manual.tex").read_bytes() == before


def test_preflight_does_not_leave_partial_output(tmp_path, monkeypatch):
    monkeypatch.setattr("green.manual.shutil.which", lambda _: None)
    output = tmp_path / "book"
    with pytest.raises(InvalidInput, match="pdflatex"):
        build_manual(output, pdf=True)
    assert not output.exists()
    with pytest.raises(InvalidInput, match="cannot be combined"):
        build_manual(output, sources_only=True, with_hb=True)
    assert not output.exists()


def test_tex_escaping_and_all_chapter_assets():
    assert tex_escape("a_b & 95%") == r"a\_b \& 95\%"
    assert tex_escape("\\{$}") == r"\textbackslash{}\{\$\}"
    assets = resources.files("green").joinpath("manual_content")
    preamble = assets.joinpath("manual.tex").read_text()
    for resource in assets.iterdir():
        if resource.name.endswith(".tex"):
            assert "\ngreen next\n" not in resource.read_text(), resource.name
    assert r"\lstset{style=greenbash}" in preamble
    assert "language=bash" in preamble
    assert "stringstyle=" in preamble and "commentstyle=" in preamble
    assert "morekeywords={green,ep,runway,uv}" in preamble
    assert all(
        assets.joinpath(name).is_file()
        for name in (
            "01-question.tex",
            "02-design.tex",
            "02-setup.tex",
            "03-fielding.tex",
            "04-estimation.tex",
            "05-simulation.tex",
            "06-decisions.tex",
            "references.tex",
        )
    )


def test_bundled_screenshots_have_provenance_and_real_png_dimensions():
    assets = resources.files("green").joinpath("manual_content")
    manifest = json.loads(assets.joinpath("screenshots.json").read_text())
    assert manifest["kind"].startswith("Runway static preview")
    assert manifest["question"] == "choice_v1_t1"
    assert (
        manifest["runway_source"]["vcs_info"]["commit_id"]
        == "9fcba0bc91e424d8e52e1170c0e6bb50fb4cbbbf"
    )
    assert manifest["check"]["surveys"][0]["summary"]["drawn"] == 24
    for screenshot in manifest["screenshots"]:
        raw = assets.joinpath(screenshot["file"]).read_bytes()
        assert raw.startswith(b"\x89PNG\r\n\x1a\n")
        assert "sha256:" + hashlib.sha256(raw).hexdigest() == screenshot["sha256"]
        viewport = screenshot["viewport"]
        assert struct.unpack(">II", raw[16:24]) == (
            2 * viewport["width"],
            2 * viewport["height"],
        )
        assert "Which option would you choose?" in screenshot["visible_panel_text"]
    chapter = assets.joinpath("03-fielding.tex").read_text()
    assert "runway render robot-jobs/survey.ep --schema" in chapter
    assert "one 12-task version per household" in chapter
    assert "contacts Expected Parrot" in chapter


def test_design_command_is_explained_before_the_math():
    chapter = (
        resources.files("green").joinpath("manual_content", "02-design.tex").read_text()
    )
    assert chapter.index("From attributes to choice questions") < chapter.index(
        "A choice model"
    )
    for flag in (
        "--name main",
        "--method bayesian-d-optimal",
        "--tasks-per-respondent 12",
        "--alternatives 3",
        "--versions 2",
        "--seed 20260907",
    ):
        assert "\\code{" + flag + "}" in chapter
    assert "This command supplies no priors." in chapter
    assert "96 rows" in chapter
    assert "does not implement that assignment" in chapter
    assert "green design inspect main" in chapter


def test_choice_model_explains_assumptions_with_robot_examples():
    chapter = (
        resources.files("green").joinpath("manual_content", "02-design.tex").read_text()
    )
    choice = chapter.split(r"\section{A choice model}", 1)[1].split(
        r"\section{The information in a design}", 1
    )[0]
    for explanation in (
        "additivity across attributes",
        "chores-by-reliability",
        "hard screening rule",
        "not estimates from our synthetic run",
        "Choice-level error",
        "independence of irrelevant alternatives",
        "duplicate listing",
        "does not automatically model fatigue",
        "Why utility has no natural zero or unit",
    ):
        assert explanation in choice
    assert choice.index("What the error term means") < choice.index(r"\label{eq:logit}")


def test_setup_listings_are_explicit_and_reject_external_commands():
    assets = resources.files("green").joinpath("manual_content")
    source = assets.joinpath("02-setup.tex").read_text()
    commands = setup_commands(source)
    assert commands[0] == ["init", "robot-study", "--type", "generic-conjoint"]
    assert not any(args[:2] == ["study", "import"] for args in commands)
    assert len([args for args in commands if args[:2] == ["dimension", "add"]]) == 6
    assert len([args for args in commands if args[:2] == ["level", "label"]]) == 11
    assert ["option", "none", "--enable"] in commands
    assert [
        "constraint",
        "add",
        "monthly_price",
        "--monotone",
        "decreasing",
    ] in commands
    assert commands[-1] == ["validate"]
    assert ["next"] not in commands
    for external in (
        "ep run jobs.ep",
        "green field build --design main",
        "cd elsewhere",
    ):
        with pytest.raises(InvalidInput):
            setup_commands(
                source + "\n\\begin{lstlisting}\n" + external + "\n\\end{lstlisting}"
            )


def test_cli_surfaces_nonconverged_hb(tmp_path, monkeypatch):
    output = str(tmp_path / "book")
    monkeypatch.setattr(
        "green.manual.build_manual",
        lambda *args, **kwargs: {
            "directory": output,
            "pdf": None,
            "manifest": output + "/build-manifest.json",
            "synthetic": True,
            "example_executed": True,
            "with_hb": True,
            "hb_converged": False,
        },
    )
    result = CliRunner().invoke(
        app, ["docs", "manual", "--output-dir", output, "--with-hb"]
    )
    assert result.exit_code == 0, result.output
    envelope = json.loads(result.output)
    assert envelope["data"]["hb_converged"] is False
    assert any(
        warning["code"] == "MCMC_NOT_CONVERGED" for warning in envelope["warnings"]
    )


def test_complete_offline_example(tmp_path, monkeypatch):
    # Inner invocations must remain JSON even in a user's human-output environment.
    monkeypatch.setenv("GREEN_HUMAN_OUTPUT", "true")
    output = tmp_path / "book"
    result = build_manual(output, respondents=24)
    assert result["example_executed"] and result["synthetic"]
    data = json.loads((output / "results.json").read_text())
    scenarios = data["scenarios"]
    validation = data["validation"]
    assert validation["plan"]["design_equivalence"]["decoded_tables_identical"]
    assert len(validation["plan"]["train_ids"]) == 18
    assert len(validation["plan"]["test_ids"]) == 6
    assert validation["quality"]["complete"]["valid"]
    assert not validation["quality"]["missing"]["valid"]
    assert not validation["quality"]["duplicate"]["valid"]
    assert validation["models"]["missing_mnl"]["coverage"]["tasks_excluded"] == 2
    assert len(validation["expected_failures"]) == 2
    assert len(validation["decisions"]) == 5
    for score in validation["scores"].values():
        assert score["tasks"] == 72 and score["respondents"] == 6
        assert sum(bin_["tasks"] for bin_ in score["calibration"]) == 72
        assert all(
            np.isclose(sum(row["probabilities"]), 1) for row in score["predictions"]
        )
    assert np.isclose(validation["scores"]["uniform"]["log_loss"], np.log(4))
    assert validation["plan"]["source_hashes"]["synthetic-results.ep"] == file_hash(
        output / "synthetic-results.ep"
    )
    assert (output / "validation/modifications.json").exists()
    assert (output / "generated/validation.tex").exists()
    from green.manual_validation import score_validation_models
    from green.errors import ValidationFailed

    with pytest.raises(ValidationFailed, match="fitted only"):
        score_validation_models(output / "validation/study", ["complete_mnl"])
    assert scenarios["interaction"]["verification"]["passed"]
    assert scenarios["interaction"]["diagnostics"]["identifiability"]["identifiable"]
    competition = scenarios["competitive"]
    assert competition["verification"]["passed"]
    assert competition["definitions"]["housekeepers"] == data["offerings"]
    assert "Private" not in competition["definitions"]["without_private"]
    allocations = {
        name: {row["product"]: row["share"] for row in sim["products"]}
        for name, sim in competition["simulations"]["mnl"].items()
    }
    original, twin = allocations["housekeepers"], allocations["identical_entrant"]
    assert np.isclose(twin["Private"], original["Private"] / (1 + original["Private"]))
    assert np.isclose(twin["Private"], twin["Twin"])
    assert np.isclose(
        original["Basic"] / original["Complete"], twin["Basic"] / twin["Complete"]
    )
    for shares in allocations.values():
        assert np.isclose(sum(shares.values()), 1)
    for log in (
        output / "scenario-commands.json",
        output / "interaction/commands.json",
    ):
        audit = json.loads(log.read_text())
        assert all("--force" not in record["argv"] for record in audit)
        assert all(record["envelope"]["status"] == "ok" for record in audit)
    assert (output / "interaction/synthetic-results.ep").exists()
    assert not Store(output / "study").state().get("interactions")
    assert data["choice_tasks"] == 288 and data["hb"] is None
    assert data["wtp"]["price_slope"] < 0
    for simulation in data["simulations"].values():
        assert np.isclose(sum(row["share"] for row in simulation["products"]), 1)
        assert all(0 <= row["share"] <= 1 for row in simulation["products"])
    assert np.isclose(sum(data["truth_shares"].values()), 1)
    assert len(data["sensitivity"]["values"]) == 7
    records = json.loads((output / "commands.json").read_text())
    commands = [record["argv"][5:] for record in records]
    assert [args[:2] for args in commands if args[0] == "field"] == [["field", "build"]]
    assert not any(args[:2] == ["data", "import"] for args in commands)
    assert any(args[:2] == ["data", "import-edsl"] for args in commands)
    assert commands[-1] == ["next"]
    assert records[-1]["envelope"]["data"]["phase"] == "complete"
    assert all(record["envelope"]["status"] == "ok" for record in records)
    text = (output / "generated/results.tex").read_text()
    assert "HB has not been run" in text and "Synthetic teaching data" in text
    assert r"\input{generated/visualizations.tex}" in text
    charts = (output / "generated/visualizations.tex").read_text()
    assert "coordinates" in charts
    assert "Known fictional segments, not estimated segments" in charts
    assert "No confidence bands were estimated" in charts
    # Stacked bar labels must show each segment's share, not cumulative endpoints.
    assert "point meta=explicit" in charts
    visuals = json.loads((output / "generated/visualizations.json").read_text())
    assert visuals["source_hashes"]["results.json"] == file_hash(
        output / "results.json"
    )
    assert visuals["source_hashes"]["synthetic-truth.json"] == file_hash(
        output / "synthetic-truth.json"
    )
    assert all(
        np.isclose(sum(row["shares"].values()), 1) for row in visuals["allocations"]
    )
    for row, original in zip(visuals["price_sweep"], data["sensitivity"]["values"]):
        assert row["private_share"] == original["share"]
        assert np.isclose(sum(row["shares"].values()), 1)
        assert row["revenue_index"] == row["price"] * row["private_share"]
    assert (
        len(visuals["optimization_candidates"]) == data["optimization"]["n_evaluated"]
    )
    assert (
        visuals["candidate_best"]["price"]
        == data["optimization"]["best"]["configuration"]["monthly_price"]
    )
    assert sum(row["n"] for row in visuals["known_segments"]) == 24
    for product, share in data["truth_shares"].items():
        assert np.isclose(
            sum(row["shares"][product] * row["n"] for row in visuals["known_segments"])
            / 24,
            share,
        )
    transcript = (output / "generated/commands.txt").read_text()
    assert "--project-dir" not in transcript
    assert (
        "green init study --type generic-conjoint\ncd study\ngreen project describe"
        in transcript
    )
    assert "study import" not in transcript
    definition_commands = setup_commands((output / "02-setup.tex").read_text())
    assert "green next" not in transcript
    assert [args for args in commands if args != ["next"]][
        : len(definition_commands)
    ] == [
        ["init", str(output / "study"), *args[2:]] if args[0] == "init" else args
        for args in definition_commands
    ]
    assert all(commands[2 * i + 1] == ["next"] for i in range(len(definition_commands)))
    reference = validate_spec(json.loads((output / "housekeeper.json").read_text()))
    store = Store(output / "study")
    state = store.state()
    assert store.project()["description"] == reference["description"]
    assert state["option_none"] == reference["state"]["option_none"]
    assert set(state["constraints"]) == set(reference["state"]["constraints"])
    for name, constraint in reference["state"]["constraints"].items():
        assert all(
            state["constraints"][name][key] == value
            for key, value in constraint.items()
        )
    assert set(state["dimensions"]) == set(reference["state"]["dimensions"])
    for name, dimension in reference["state"]["dimensions"].items():
        actual = state["dimensions"][name]
        for key, value in dimension.items():
            if key == "candidate_values":
                assert list(map(float, actual[key])) == list(map(float, value))
            else:
                assert actual[key] == value, (name, key)
    assert "green data import-edsl ../synthetic-results.ep" in transcript
    assert "green estimate mnl --data synthetic --name mnl" in transcript
    manifest = json.loads((output / "build-manifest.json").read_text())
    assert "study/.green/designs/main/design.parquet" in manifest["files"]
    assert all(
        file_hash(output / name) == digest for name, digest in manifest["files"].items()
    )
    # Execute the printed generation step against a fresh copy of this design.
    chapter = (output / "03-fielding.tex").read_text()
    assert "Two routes to the same analysis table" in chapter
    assert "do not import this abbreviated illustration" in chapter
    assert "green data quality human_field_run" in chapter
    assert "The design supplies $x_{tj}$" in chapter
    script = chapter.split("python - <<'PY'\n", 1)[1].split("\nPY\n", 1)[0]
    replay_study = tmp_path / "replay" / "robot-study"
    replay_design = replay_study / ".green/designs/main/design.parquet"
    replay_design.parent.mkdir(parents=True)
    shutil.copy2(output / "study/.green/designs/main/design.parquet", replay_design)
    shutil.copytree(output / "study/robot-jobs", replay_study / "robot-jobs")
    monkeypatch.chdir(replay_study)
    exec(compile(script, "manual-synthetic-generation", "exec"), {})
    response_path = replay_study.parent / "synthetic-results.ep"
    expected, truth = synthetic_responses(read_table_payload(replay_design), 120)
    expected["design_hash"] = file_hash(replay_design)
    replay_results = load_results(response_path)
    assert len(replay_results) == 120
    assert all(len(item.answer) == 12 for item in replay_results)
    normalized = json.loads((output / "synthetic-responses.json").read_text())
    assert (output / "synthetic-responses.json").read_bytes() == (
        output / "study/.green/data/synthetic/normalized-source.json"
    ).read_bytes()
    original, _ = synthetic_responses(read_table_payload(replay_design), 24)
    assert [
        {key: row[key] for key in original["responses"][0]}
        for row in normalized["responses"]
    ] == original["responses"]
    assert normalized["assignments"] == original["assignments"]
    assert store.state()["data"]["synthetic"]["source"].endswith("synthetic-results.ep")
    assert "synthetic-results.ep" in manifest["files"]
    assert json.loads((replay_study.parent / "synthetic-truth.json").read_text()) == {
        "synthetic": True,
        "parameters": truth,
    }
    before = response_path.read_bytes()
    with pytest.raises(InvalidInput, match="outputs already exist"):
        exec(compile(script, "manual-synthetic-generation", "exec"), {})
    assert response_path.read_bytes() == before
    monkeypatch.chdir(output / "study")
    short_command = CliRunner().invoke(
        app, ["report", "partworths", "mnl"], env={"GREEN_HUMAN_OUTPUT": "false"}
    )
    assert short_command.exit_code == 0, short_command.output
    assert json.loads(short_command.output)["data"]["partworths"] == data["partworths"]
