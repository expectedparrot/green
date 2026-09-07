"""Executable teaching checks, not a general-purpose validation CLI."""

from collections import defaultdict
from copy import deepcopy
import json
from pathlib import Path

import numpy as np
from scipy.special import logsumexp

from .errors import InvalidInput, ValidationFailed
from .inference import load_model_payload
from .quality import evaluate_choice_quality
from .schemas import read_table_payload
from .simulation import coefficient_ensemble, utility_matrix
from .store import Store, file_hash, write_json

SPLIT_SEED = 20260909


def validation_plan(assignments, seed=SPLIT_SEED):
    """Choose IDs without consulting answers, durations, or generator truth."""
    ids = sorted(assignments)
    if len(ids) < 24:
        raise InvalidInput("Validation exercise needs at least 24 households.", {})
    shuffled = np.random.default_rng(seed).permutation(ids).tolist()
    n_test, n_flagged = max(1, len(ids) // 4), max(1, len(ids) // 10)
    return {
        "seed": seed,
        "target": "new households, familiar design tasks",
        "train_ids": sorted(shuffled[n_test:]),
        "test_ids": sorted(shuffled[:n_test]),
        "missing_ids": sorted(
            np.random.default_rng(seed + 1)
            .choice(ids, n_flagged, replace=False)
            .tolist()
        ),
        "fast_ids": sorted(
            np.random.default_rng(seed + 2)
            .choice(ids, n_flagged, replace=False)
            .tolist()
        ),
        "duplicate_id": ids[0],
        "duration_cutoff_seconds": 60,
        "duration_rule": "Invented total completion time: 20 seconds for flagged IDs, 360 otherwise; sensitivity analysis only.",
    }


def prepare_validation_inputs(source_root, output_dir):
    """Derive inspectable EP variants from the original saved Results; no new choices."""
    from edsl import Results

    source_root, output_dir = Path(source_root), Path(output_dir)
    if (output_dir / "plan.json").exists():
        raise InvalidInput(
            "Validation inputs already exist; use a new exercise directory.", {}
        )
    ledger_path = source_root / "synthetic-assignments.json"
    ledger = json.loads(ledger_path.read_text())
    source_design = source_root / "study/.green/designs/main/design.parquet"
    target_design = output_dir / "study/.green/designs/main/design.parquet"
    source_map = source_root / "study/robot-jobs/question-map.json"
    target_map = output_dir / "study/robot-jobs/question-map.json"
    if ledger["design_hash"] != file_hash(source_design):
        raise ValidationFailed(
            "The original assignment ledger is not bound to its design."
        )
    if read_table_payload(source_design) != read_table_payload(
        target_design
    ) or json.loads(source_map.read_text()) != json.loads(target_map.read_text()):
        raise ValidationFailed(
            "Validation import requires identical design rows and question mappings."
        )
    plan = validation_plan(ledger["assignments"])
    plan["design_equivalence"] = {
        "source_hash": file_hash(source_design),
        "target_hash": file_hash(target_design),
        "decoded_tables_identical": True,
        "question_maps_identical": True,
    }
    # Project-specific Parquet metadata can differ despite identical decoded tables.
    ledger = {**ledger, "design_hash": file_hash(target_design)}
    plan["source_hashes"] = {
        "synthetic-results.ep": file_hash(source_root / "synthetic-results.ep"),
        "synthetic-assignments.json": file_hash(ledger_path),
    }
    # Save the split before loading any answers. The answer key is never opened.
    output_dir.mkdir(parents=True, exist_ok=True)
    write_json(output_dir / "plan.json", plan)
    original = Results.git.load(source_root / "synthetic-results.ep")
    mapping = json.loads(
        (source_root / "study/robot-jobs/question-map.json").read_text()
    )
    by_id = {row.agent.name: row for row in original}
    if len(by_id) != len(original) or set(by_id) != set(ledger["assignments"]):
        raise ValidationFailed(
            "Teaching source must contain one EP result per assigned household."
        )
    missing = deepcopy(by_id)
    removed = []
    for rid in plan["missing_ids"]:
        version, task = sorted(ledger["assignments"][rid])[-1]
        question = next(
            q
            for q, entry in mapping.items()
            if (entry["version"], entry["task_id"]) == (version, task)
        )
        missing[rid].answer.pop(question)
        removed.append(
            {
                "respondent_id": rid,
                "question": question,
                "version": version,
                "task_id": task,
            }
        )
    variants = {
        "complete": list(by_id.values()),
        "missing": list(missing.values()),
        "duplicate": [
            *deepcopy(list(by_id.values())),
            deepcopy(by_id[plan["duplicate_id"]]),
        ],
        "screened": [
            row for rid, row in missing.items() if rid not in plan["fast_ids"]
        ],
        "train": [by_id[rid] for rid in plan["train_ids"]],
        "test": [by_id[rid] for rid in plan["test_ids"]],
    }
    for name, rows in variants.items():
        destination = output_dir / f"{name}.ep"
        if destination.exists():
            raise InvalidInput(
                "Validation result destination already exists.",
                {"path": str(destination)},
            )
        Results(survey=original.survey, data=deepcopy(rows)).git.save(destination)
        ids = {row.agent.name for row in rows}
        write_json(
            output_dir / f"{name}-assignments.json",
            {
                "design_hash": ledger["design_hash"],
                "assignments": {
                    rid: tasks
                    for rid, tasks in ledger["assignments"].items()
                    if rid in ids
                },
            },
        )
    write_json(
        output_dir / "modifications.json",
        {
            "synthetic": True,
            "missing_answers": removed,
            "duplicated_result_id": plan["duplicate_id"],
            "screened_respondents": [
                {"respondent_id": rid, "reason": "invented duration below 60 seconds"}
                for rid in plan["fast_ids"]
            ],
            "durations": [
                {
                    "respondent_id": rid,
                    "completion_seconds": 20 if rid in plan["fast_ids"] else 360,
                }
                for rid in sorted(by_id)
            ],
            "note": "Durations are a fabricated sidecar, not recorded EP timings or a Green speed detector. Original Results remain unchanged.",
        },
    )
    return plan


def score_choices(payload, dimensions, design, responses, assignments, train_ids):
    """Score new-household choices using population class weights, never test membership."""
    if set(train_ids) & set(assignments):
        raise ValidationFailed("Held-out households overlap the training set.")
    quality = evaluate_choice_quality(design, responses, assignments)
    if not quality["valid"]:
        raise ValidationFailed(
            "Held-out choices must be structurally complete.", quality
        )
    lookup = {
        (row["version"], row["task_id"], row["alternative_id"]): row
        for row in design["rows"]
    }
    grouped = defaultdict(list)
    for row in responses:
        grouped[row["respondent_id"], row["version"], row["task_id"]].append(row)
    if payload is not None:
        terms, vectors, weights, aggregation = coefficient_ensemble(payload)
        if aggregation == "respondent":
            raise InvalidInput(
                "New-household scoring cannot reuse fitted household coefficients.", {}
            )
    predictions = []
    for (rid, version, task), rows in sorted(grouped.items()):
        rows = sorted(rows, key=lambda row: row["alternative_id"])
        products = {}
        for row in rows:
            profile = lookup[version, task, row["alternative_id"]]
            name = "__none__" if profile.get("is_none") else str(row["alternative_id"])
            products[name] = (
                {}
                if profile.get("is_none")
                else {dim: profile[dim] for dim in dimensions}
            )
        chosen = next(i for i, row in enumerate(rows) if row["choice"])
        if payload is None:
            logp = np.full(len(rows), -np.log(len(rows)))
        else:
            utilities = vectors @ utility_matrix(terms, products, dimensions).T
            class_logp = utilities - logsumexp(utilities, axis=1, keepdims=True)
            with np.errstate(divide="ignore"):
                logp = logsumexp(np.log(weights)[:, None] + class_logp, axis=0)
        probabilities = np.exp(logp)
        outcome = np.eye(len(rows))[chosen]
        top = np.flatnonzero(
            np.isclose(probabilities, probabilities.max(), rtol=0, atol=1e-12)
        )
        predictions.append(
            {
                "respondent_id": rid,
                "version": version,
                "task_id": task,
                "alternative_ids": [row["alternative_id"] for row in rows],
                "chosen_index": chosen,
                "probabilities": probabilities.tolist(),
                "log_loss": float(-logp[chosen]),
                "brier": float(np.sum((probabilities - outcome) ** 2)),
                "accuracy": float(chosen in top) / len(top),
                "confidence": float(probabilities.max()),
            }
        )
    calibration = []
    for low, high in zip(np.arange(0, 1, 0.2), np.arange(0.2, 1.01, 0.2)):
        subset = [
            row
            for row in predictions
            if low <= row["confidence"] and (row["confidence"] < high or high >= 1)
        ]
        if subset:
            calibration.append(
                {
                    "lower": float(low),
                    "upper": float(high),
                    "tasks": len(subset),
                    "confidence": float(np.mean([r["confidence"] for r in subset])),
                    "accuracy": float(np.mean([r["accuracy"] for r in subset])),
                }
            )
    return {
        "tasks": len(predictions),
        "respondents": len(assignments),
        **{
            key: float(np.mean([row[key] for row in predictions]))
            for key in ("log_loss", "brier", "accuracy")
        },
        "calibration": calibration,
        "predictions": predictions,
    }


def expected_quality_failure(run, args, required_code):
    """An intentional negative example must fail for the anticipated quality reason."""
    try:
        run.command(*args)
    except ValidationFailed:
        envelope = run.records[-1]["envelope"]
        codes = {
            issue["code"]
            for error in envelope.get("errors", [])
            for issue in error.get("context", {}).get("blocking_issues", [])
        }
        if required_code not in codes:
            raise
        run.next()
        return {"command": list(args), "codes": sorted(codes)}
    raise ValidationFailed("The intentionally invalid example unexpectedly fitted.")


def score_validation_models(project, model_names):
    """Replay the manual's holdout scoring with explicit model/data provenance checks."""
    project = Path(project).resolve()
    directory = project.parent
    plan = json.loads((directory / "plan.json").read_text())
    store = Store(project)
    state = store.state()
    design_path = project / ".green/designs/main/design.parquet"
    design_hash = file_hash(design_path)
    data = {}
    for name in ("train", "test"):
        event = state["data"][name]
        path = project / event["path"] / "responses.parquet"
        if (
            file_hash(path) != event["artifact_hash"]
            or event["design_ref"]["hash"] != design_hash
        ):
            raise ValidationFailed(
                "Holdout input artifact binding changed.", {"data": name}
            )
        data[name] = read_table_payload(path, row_key="responses")["responses"]
        ids = {row["respondent_id"] for row in data[name]}
        if ids != set(plan[f"{name}_ids"]) or set(event["assignments"]) != ids:
            raise ValidationFailed(
                "Imported households differ from the frozen split.", {"data": name}
            )
    design = read_table_payload(design_path)
    scores = {}
    for name in model_names:
        model = state["models"][name]
        if (
            model["data_ref"]
            != {"name": "train", "hash": state["data"]["train"]["artifact_hash"]}
            or model["design_ref"]["hash"] != design_hash
        ):
            raise ValidationFailed(
                "Held-out prediction requires a model fitted only to the bound training data.",
                {"model": name},
            )
        dimensions = model["definition"]["dimensions"]
        scores[name] = score_choices(
            load_model_payload(store, model),
            dimensions,
            design,
            data["test"],
            state["data"]["test"]["assignments"],
            plan["train_ids"],
        )
    if not scores:
        raise InvalidInput("Choose at least one fitted training model.", {})
    scores["uniform"] = score_choices(
        None,
        dimensions,
        design,
        data["test"],
        state["data"]["test"]["assignments"],
        plan["train_ids"],
    )
    write_json(directory / "holdout-scores.json", scores)
    return scores


def run_validation_exercise(root, base):
    from .manual import ExampleRun, SEED, setup_commands
    from .manual_inference import verify_extended_reports

    directory = root / "validation"
    directory.mkdir()
    run = ExampleRun(directory)
    for args in setup_commands((root / "02-setup.tex").read_text()):
        if args[0] == "init":
            args = ["init", str(run.project), *args[2:]]
        run.command(*args)
        run.next()
    run.command(
        "design",
        "generate",
        "--name",
        "main",
        "--method",
        "bayesian-d-optimal",
        "--tasks-per-respondent",
        "12",
        "--alternatives",
        "3",
        "--versions",
        "2",
        "--seed",
        str(SEED),
    )
    run.next()
    design_path = run.project / ".green/designs/main/design.parquet"
    if read_table_payload(design_path) != read_table_payload(
        root / "study/.green/designs/main/design.parquet"
    ):
        raise ValidationFailed(
            "Validation study must reproduce the original design exactly."
        )
    run.command(
        "field",
        "build",
        "--design",
        "main",
        "--job-name",
        "main",
        "--output-dir",
        run.project / "robot-jobs",
    )
    run.next()
    plan = prepare_validation_inputs(root, directory)
    quality = {}
    # Import training last: Green's guide tracks the latest imported dataset.
    # The holdout is scored, never fitted just to satisfy a next-step suggestion.
    for name in ("complete", "missing", "duplicate", "screened", "test", "train"):
        path = directory / f"{name}.ep"
        ledger = directory / f"{name}-assignments.json"
        run.command(
            "data",
            "import-edsl",
            path,
            "--design",
            "main",
            "--job-name",
            "main",
            "--assignments",
            ledger,
            "--name",
            name,
        )
        run.next()
        quality[name] = run.command("data", "quality", name)["data"]
        run.next()
    failures = [
        expected_quality_failure(
            run,
            ["estimate", "mnl", "--data", "missing", "--name", "missing_fail"],
            "TASK_CHOICE_COUNT_INVALID",
        ),
        expected_quality_failure(
            run,
            [
                "estimate",
                "mnl",
                "--data",
                "duplicate",
                "--name",
                "duplicate_fail",
                "--missing-choice-policy",
                "drop-task",
            ],
            "DUPLICATE_RESPONSE_ROW",
        ),
    ]
    models = {}
    for name, data, policy in (
        ("complete_mnl", "complete", None),
        ("missing_mnl", "missing", "drop-task"),
        ("screened_mnl", "screened", "drop-task"),
        ("train_mnl", "train", None),
    ):
        args = ["estimate", "mnl", "--data", data, "--name", name]
        if policy:
            args += ["--missing-choice-policy", policy]
        models[name] = run.command(*args)["data"]["diagnostics"]
        run.next()
    starts = []
    for i in range(2):
        name = f"train_lc{i + 1}"
        diagnostic = run.command(
            "estimate",
            "latent-class",
            "--data",
            "train",
            "--name",
            name,
            "--classes",
            "2",
            "--iterations",
            "500",
            "--seed",
            str(SPLIT_SEED + i),
        )["data"]["diagnostics"]
        models[name] = diagnostic
        starts.append({"name": name, "seed": SPLIT_SEED + i, "diagnostics": diagnostic})
        run.next()
    selected = max(
        starts,
        key=lambda row: (
            row["diagnostics"]["converged"],
            row["diagnostics"]["log_likelihood"],
        ),
    )["name"]
    # Fit selection uses training likelihood only. Score the test answers afterward.
    scores = score_validation_models(run.project, ["train_mnl", selected])
    run.command("market", "create", "housekeepers")
    for name, values in base["offerings"].items():
        run.command(
            "market",
            "add-product",
            "housekeepers",
            name,
            *[f"{key}={value}" for key, value in values.items()],
        )
    run.next()
    decisions = []
    for model in ("complete_mnl", "missing_mnl", "screened_mnl", "train_mnl", selected):
        sweep = run.command(
            "market",
            "sensitivity",
            model,
            "--market",
            "housekeepers",
            "--vary",
            "Private.monthly_price",
            "--range",
            "199:799:100",
        )["data"]["sensitivity"]
        rows = [
            {"price": row["value"], "revenue_index": row["value"] * row["share"]}
            for row in sweep["values"]
        ]
        best = max(rows, key=lambda row: row["revenue_index"])
        decisions.append(
            {"model": model, "best": best, "prices": rows, "diagnostics": models[model]}
        )
        run.next()
    # Verification requires reports for the most recent analysis, even if another
    # start had the higher training likelihood. Preserve reports for both starts.
    for model in ("train_lc1", "train_lc2"):
        for kind in ("partworths", "importance", "wtp"):
            run.command(
                "report",
                "save",
                "--name",
                f"{model}_{kind}",
                "--kind",
                kind,
                "--input",
                model,
            )
            run.next()
    verification = verify_extended_reports(run)
    result = {
        "schema": "green-manual-validation-v1",
        "synthetic": True,
        "plan": plan,
        "quality": quality,
        "expected_failures": failures,
        "models": models,
        "class_starts": starts,
        "selected_class_model": selected,
        "scores": scores,
        "decisions": decisions,
        "report_verification": verification,
        "generator_hash": file_hash(Path(__file__)),
    }
    write_json(directory / "results.json", result)
    return result


def render_validation(result):
    from .manual import tex_escape

    plan, scores = result["plan"], result["scores"]
    selected = result["selected_class_model"]
    names = {"uniform": "Uniform", "train_mnl": "Pooled MNL", selected: "Two classes"}
    lines = [
        r"\clearpage\section{What the deliberately imperfect data triggered}",
        r"All changes are injected into copies of the native synthetic EP Results. The original source is unchanged. Green's quality command returns a successful command envelope even when its \code{data.valid} field is false; inspect the actual quality findings.\par",
        r"\begin{tabular}{lrrrr}\toprule Dataset & Households & Expected tasks & Valid tasks & Invalid tasks\\\midrule",
    ]
    for name in ("complete", "missing", "duplicate", "screened"):
        counts = result["quality"][name]["counts"]
        lines.append(
            f"{name.title()} & {counts['respondents']} & {counts['tasks_expected']} & {counts['tasks_complete']} & {counts['tasks_invalid']}"
            + r"\\"
        )
    lines += [
        r"\bottomrule\end{tabular}\par\medskip",
        rf"The missing-answer copy removes one answer for each of {len(plan['missing_ids'])} households while retaining their assignments. Default estimation rejects it; the explicit drop-task fit excludes only invalid tasks. The duplicated submission is rejected even with drop-task. The timing sensitivity removes {len(plan['fast_ids'])} entire households, using an invented 60-second total-duration cutoff.\par",
        r"The original complete file supplies a known-clean reference because we authored the corruption. A real duplicate requires source investigation: repeated waves, ID collisions and accidental reimports need different resolutions. Do not overwrite the raw source or arbitrarily keep a preferred answer.\par",
        r"\subsection{The fitted models retain their exclusions}",
        r"\begin{tabular}{lrrr}\toprule Fit & Tasks used & Tasks excluded & Converged\\\midrule",
    ]
    for name in ("complete_mnl", "missing_mnl", "screened_mnl"):
        diagnostic = result["models"][name]
        coverage = diagnostic["coverage"]
        lines.append(
            f"{tex_escape(name)} & {coverage['tasks_used']} & {coverage['tasks_excluded']} & {diagnostic['converged']}"
            + r"\\"
        )
    lines += [
        r"\bottomrule\end{tabular}\par\medskip",
        r"Tasks excluded in this table count invalid assigned tasks within each imported dataset, not households removed before the screened import. The separate screening ledger records those whole-household removals. A clean post-filter quality check does not establish that the filter was justified.",
        r"\clearpage\section{Predicting choices of unseen households}",
        rf"The fixed split contains {len(plan['train_ids'])} training households and {len(plan['test_ids'])} held-out households. Each held-out household contributes 12 tasks drawn from the same two design versions. These are new households, not new product profiles or real customers.\par",
        r"\begin{tabular}{lrrr}\toprule Prediction & Log loss & Brier score & Accuracy\\\midrule",
    ]
    for name in names:
        score = scores[name]
        lines.append(
            f"{names[name]} & {score['log_loss']:.3f} & {score['brier']:.3f} & {100 * score['accuracy']:.1f}\\%"
            + r"\\"
        )
    lines += [
        r"\bottomrule\end{tabular}\par\medskip",
        r"Lower log loss and Brier score are better. Brier score sums squared errors over all four alternatives; it is not divided by four. Accuracy uses fractional credit for exact ties, so uniform prediction receives 25\%, not an arbitrary first-option hit rate.\par",
        r"\begin{tabular}{lrr}\toprule Class-model start & Training log likelihood & Converged\\\midrule",
    ]
    for start in result["class_starts"]:
        lines.append(
            f"{tex_escape(start['name'])} & {start['diagnostics']['log_likelihood']:.3f} & {start['diagnostics']['converged']}"
            + r"\\"
        )
    lines += [
        r"\bottomrule\end{tabular}\par\medskip",
        rf"Selected training-only start: {tex_escape(selected)}. Pooled convergence: {result['models']['train_mnl']['converged']}; selected class-model convergence: {result['models'][selected]['converged']}. Any unconverged fit is provisional, regardless of its apparent score. No significance test or prediction interval is supplied. Tasks within a household are dependent; a large task count is not an equally large independent sample.\par",
        r"\subsection{Calibration of the most likely alternative}",
        r"\begin{tikzpicture}\begin{axis}[width=.8\textwidth,height=6cm,xmin=0,xmax=1,ymin=0,ymax=1,xlabel={Mean predicted top-choice probability},ylabel={Observed top-choice frequency},legend style={at={(.02,.98)},anchor=north west},grid=major]",
        r"\addplot[gray,dashed] coordinates {(0,0) (1,1)};\addlegendentry{Calibrated reference}",
    ]
    for name, color in (("train_mnl", "RobotBlue"), (selected, "RobotTeal")):
        coords = " ".join(
            f"({row['confidence']:.6f},{row['accuracy']:.6f})"
            for row in scores[name]["calibration"]
        )
        lines.append(
            rf"\addplot[color={color},mark=*,only marks] coordinates {{{coords}}};\addlegendentry{{{names[name]}}}"
        )
    lines += [
        r"\end{axis}\end{tikzpicture}\par",
        r"Points use fixed probability bins of width .2; empty bins are omitted, and each point is a bin average, not an individual household. Bin counts and every task probability are saved in the validation results. No error bars are estimated; sparse bins are especially noisy. Near-diagonal points do not validate real-world purchase probabilities.",
        r"\clearpage\section{Would an analysis choice change the price decision?}",
        r"The candidate is still the Private robot; its chores, reliability and privacy features and both rival offers are fixed. We vary only its monthly price over the same seven-point grid. Every curve shows the shortfall from that model's own largest price-times-share index, making near-ties visible. Zero is that model's grid winner, not zero business risk.\par",
    ]
    labels = {
        "complete_mnl": "Complete MNL",
        "missing_mnl": "Drop missing tasks",
        "screened_mnl": "Also screen timing",
        "train_mnl": "Training MNL",
        selected: "Training classes",
    }
    for title, model_names in (
        ("Data-handling sensitivity", ("complete_mnl", "missing_mnl", "screened_mnl")),
        ("Model sensitivity on identical training households", ("train_mnl", selected)),
    ):
        lines += [
            rf"\subsection{{{title}}}",
            r"\begin{tikzpicture}\begin{axis}[width=.9\textwidth,height=5.2cm,xlabel={Private monthly price (USD)},ylabel={Index shortfall},xtick={199,299,399,499,599,699,799},legend style={at={(.5,-.3)},anchor=north,legend columns=2},grid=major]",
        ]
        for name, color in zip(model_names, ("RobotBlue", "RobotTeal", "RobotOrange")):
            decision = next(row for row in result["decisions"] if row["model"] == name)
            coords = " ".join(
                f"({row['price']:.0f},{decision['best']['revenue_index'] - row['revenue_index']:.6f})"
                for row in decision["prices"]
            )
            lines.append(
                rf"\addplot[color={color},mark=*,thick] coordinates {{{coords}}};\addlegendentry{{{labels[name]}}}"
            )
        lines += [r"\end{axis}\end{tikzpicture}\par\medskip"]
    lines += [
        r"\clearpage\subsection{Keep the decision conditional}",
        r"\begin{tabular}{lrr}\toprule Analysis & Grid winner (USD/month) & Best index\\\midrule",
    ]
    for decision in result["decisions"]:
        lines.append(
            f"{labels[decision['model']]} & {decision['best']['price']:.0f} & {decision['best']['revenue_index']:.2f}"
            + r"\\"
        )
    lines += [
        r"\bottomrule\end{tabular}\par\medskip",
        rf"On the held-out choices, the class model's log loss minus pooled MNL's is {scores[selected]['log_loss'] - scores['train_mnl']['log_loss']:.4f}; their accuracies are {100 * scores[selected]['accuracy']:.1f}\% and {100 * scores['train_mnl']['accuracy']:.1f}\%, respectively. Compare that predictive evidence with the grid winners above: a similar overall score need not imply the same decision. These small score differences have no estimated significance level.\par",
        r"These are fitted point decisions, not selection-adjusted confidence statements. A stable winner across these perturbations is useful but cannot rule out other missingness mechanisms, omitted preferences, changed competitors, or sampling uncertainty. Earlier bootstrap price comparisons address a different uncertainty. No model was chosen or retuned using the held-out score.\par",
        r"This retrospective teaching example had already been explored in earlier chapters. Its newly refitted models obey the saved household split, but it is not a pristine prospective external test. In a real study, reserve validation data before exploratory analysis and obtain new evidence after repeated tuning.\par",
        r"The separate \code{validation/} directory retains native EP variants, assignment ledgers, the split plan, injected modifications, failed-command evidence, fitted models and every held-out prediction. Reports for both training class-model starts are saved and checked, including the most recent analysis required by the guide. This does not certify the deliberately invalid example datasets or the discretionary timing screen.",
    ]
    return "\n".join(lines) + "\n"
