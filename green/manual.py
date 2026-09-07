"""Export and build the executable manual without credentials or external fielding."""

from __future__ import annotations

from collections import defaultdict
from importlib import resources
import json
import os
from pathlib import Path
import platform
import re
import shlex
import shutil
import subprocess
import sys

import numpy as np
import pyarrow
import scipy
from scipy.special import softmax

from . import __version__
from .errors import InvalidInput, ValidationFailed
from .schemas import read_table_payload
from .store import file_hash, write_json


SEED = 20260907


def write_synthetic_results(
    project, package, output_dir, *, respondents=120, seed=SEED, laundry_reliability=0.0
):
    """Save mathematical choices as native EP Results, never running an EP job."""
    from edsl import Agent, Model, Results, Scenario, Survey
    from edsl.results import Result

    project, package, output_dir = map(Path, (project, package, output_dir))
    paths = {
        "results": output_dir / "synthetic-results.ep",
        "assignments": output_dir / "synthetic-assignments.json",
        "truth": output_dir / "synthetic-truth.json",
    }
    if any(path.exists() for path in paths.values()):
        raise InvalidInput(
            "Synthetic outputs already exist; inspect them before proceeding.", {}
        )
    design_path = project / ".green/designs/main/design.parquet"
    manifest = json.loads((package / "manifest.json").read_text())
    if manifest.get("design", {}).get("artifact_hash") != file_hash(design_path):
        raise InvalidInput("Fielding package does not match the saved design.", {})
    design = read_table_payload(design_path)
    source, truth = synthetic_responses(
        design, respondents, seed, laundry_reliability=laundry_reliability
    )
    mapping = json.loads((package / "question-map.json").read_text())
    if mapping != manifest.get("edsl", {}).get("question_map"):
        raise InvalidInput("Question map differs from the fielding manifest.", {})
    options = {
        (entry["version"], entry["task_id"], option["alternative_id"]): (
            name,
            option["label"],
        )
        for name, entry in mapping.items()
        for option in entry["options"]
    }
    expected = {
        (row["version"], row["task_id"], row["alternative_id"])
        for row in design["rows"]
    }
    if set(options) != expected:
        raise InvalidInput(
            "Question map does not cover this design's alternatives.", {}
        )
    answers = defaultdict(dict)
    for row in source["responses"]:
        if row["choice"]:
            question, label = options[
                row["version"], row["task_id"], row["alternative_id"]
            ]
            answers[row["respondent_id"]][question] = label
    survey = Survey.git.load(package / "survey.ep")
    results = Results(
        survey=survey,
        data=[
            Result(
                agent=Agent(
                    name=rid,
                    traits={
                        "green_respondent_id": rid,
                        "synthetic": True,
                        "source_kind": source["source_kind"],
                        "seed": seed,
                    },
                ),
                scenario=Scenario({}),
                model=Model("test"),
                iteration=0,
                answer=answer,
            )
            for rid, answer in answers.items()
        ],
    )
    # Model("test") is metadata, not an executed language model.
    results.git.save(paths["results"])
    write_json(
        paths["assignments"],
        {
            "synthetic": True,
            "seed": seed,
            "design_hash": file_hash(design_path),
            "assignments": source["assignments"],
        },
    )
    write_json(paths["truth"], {"synthetic": True, "parameters": truth})
    return paths


def tex_escape(value):
    replacements = {
        "\\": r"\textbackslash{}",
        "&": r"\&",
        "%": r"\%",
        "$": r"\$",
        "#": r"\#",
        "_": r"\_",
        "{": r"\{",
        "}": r"\}",
        "~": r"\textasciitilde{}",
        "^": r"\textasciicircum{}",
    }
    return "".join(replacements.get(char, char) for char in str(value))


def synthetic_responses(
    design, n_respondents=120, seed=SEED, *, laundry_reliability=0.0
):
    """Known heterogeneous logit DGP; not an empirical or LLM respondent model."""
    if n_respondents < 24:
        raise InvalidInput(
            "The worked example requires at least 24 synthetic respondents.", {}
        )
    rng = np.random.default_rng(seed)
    tasks = defaultdict(list)
    for row in design["rows"]:
        tasks[int(row["version"]), int(row["task_id"])].append(row)
    versions = sorted({version for version, _ in tasks})
    responses, assignments, truth = [], {}, []
    for r in range(n_respondents):
        rid = f"synthetic_{r + 1:04d}"
        # Alternating known segments keep small teaching panels balanced.
        privacy_sensitive = r % 2 == 0
        parameters = {
            "intercept": float(1.2 + rng.normal(0, 0.25)),
            "chores": float(
                (0.55 if privacy_sensitive else 0.95) + rng.normal(0, 0.12)
            ),
            "reliability": float(0.65 + rng.normal(0, 0.1)),
            "preparation": float(0.4 + rng.normal(0, 0.08)),
            "remote_help": float(
                (-1.2 if privacy_sensitive else -0.15) + rng.normal(0, 0.08)
            ),
            "home_setup": float(-0.35 + rng.normal(0, 0.08)),
            "price": float(-rng.lognormal(np.log(0.004), 0.15)),
        }
        if laundry_reliability:
            parameters["laundry_reliability"] = float(laundry_reliability)
        truth.append(
            {
                "respondent_id": rid,
                "segment": "privacy_sensitive"
                if privacy_sensitive
                else "convenience_seeking",
                **parameters,
            }
        )
        version = versions[(r // 2) % len(versions)]
        assigned = sorted(key for key in tasks if key[0] == version)
        assignments[rid] = [list(key) for key in assigned]
        for key in assigned:
            profiles = sorted(tasks[key], key=lambda row: int(row["alternative_id"]))
            utilities = [synthetic_utility(profile, parameters) for profile in profiles]
            chosen = rng.choice(len(profiles), p=softmax(utilities))
            responses.extend(
                {
                    "respondent_id": rid,
                    "version": key[0],
                    "task_id": key[1],
                    "alternative_id": int(profile["alternative_id"]),
                    "choice": i == chosen,
                }
                for i, profile in enumerate(profiles)
            )
    return {
        "synthetic": True,
        "source_kind": "known-logit-teaching-generator",
        "seed": seed,
        "assignments": assignments,
        "responses": responses,
    }, truth


def synthetic_utility(profile, parameters):
    if profile.get("is_none"):
        return 0.0
    return (
        parameters["intercept"]
        + parameters["chores"]
        * {"tidy": -1, "dishes": 0, "laundry": 1}[profile["chores"]]
        + parameters["reliability"]
        * (int(profile["reliability"] == "95_percent") - 0.5)
        + parameters["preparation"]
        * (int(profile["preparation"] == "10_minutes") - 0.5)
        + parameters["remote_help"]
        * (int(profile["remote_help"] == "with_permission") - 0.5)
        + parameters["home_setup"]
        * (int(profile["home_setup"] == "marked_storage") - 0.5)
        + parameters["price"] * (float(profile["monthly_price"]) - 499)
        + parameters.get("laundry_reliability", 0.0)
        * int(profile["chores"] == "laundry")
        * int(profile["reliability"] == "95_percent")
    )


class ExampleRun:
    def __init__(self, root, record_name="commands.json"):
        self.root = root
        self.project = root / "study"
        self.records = []
        self.record_name = record_name

    def command(self, *args):
        argv = [
            sys.executable,
            "-m",
            "green.cli",
            "--project-dir",
            str(self.project),
            *map(str, args),
        ]
        env = {**os.environ, "GREEN_HUMAN_OUTPUT": "false"}
        completed = subprocess.run(
            argv, capture_output=True, text=True, timeout=900, env=env
        )
        try:
            envelope = json.loads(completed.stdout)
        except json.JSONDecodeError as exc:
            raise ValidationFailed(
                "Manual example command did not return one JSON envelope.",
                {"command": list(map(str, args)), "stderr": completed.stderr[-3000:]},
            ) from exc
        self.records.append({"argv": argv, "envelope": envelope})
        write_json(self.root / self.record_name, self.records)
        if (
            completed.returncode
            or envelope.get("status") != "ok"
            or envelope.get("errors")
        ):
            raise ValidationFailed(
                f"Manual example command failed; inspect {self.record_name}.",
                {"command": list(map(str, args)), "errors": envelope.get("errors")},
            )
        return envelope

    def next(self):
        # Record the recommendation. Never automatically publish/run a fielding job.
        return self.command("next")["data"]


def setup_commands(source):
    """Read the literal teaching listings, without invoking a shell."""
    allowed = {
        ("init",),
        ("project", "describe"),
        ("project", "show"),
        ("dimension", "add"),
        ("dimension", "list"),
        ("level", "add"),
        ("level", "label"),
        ("constraint", "add"),
        ("option", "none"),
        ("validate",),
    }
    commands = []
    for block in re.findall(
        r"\\begin\{lstlisting\}(.*?)\\end\{lstlisting\}", source, re.DOTALL
    ):
        for line in block.splitlines():
            argv = shlex.split(line, comments=True)
            if not argv or argv == ["cd", "robot-study"]:
                continue
            if argv[0] != "green" or not any(
                tuple(argv[1 : 1 + len(prefix)]) == prefix for prefix in allowed
            ):
                raise InvalidInput(
                    "Unsupported command in the manual's definition listings.",
                    {"argv": argv},
                )
            commands.append(argv[1:])
    if not commands or commands[0] != [
        "init",
        "robot-study",
        "--type",
        "generic-conjoint",
    ]:
        raise InvalidInput(
            "Manual definition must begin with the documented empty-project initialization.",
            {},
        )
    return commands


def run_example(root, *, respondents=120, with_hb=False):
    run = ExampleRun(root)
    for args in setup_commands((root / "02-setup.tex").read_text(encoding="utf-8")):
        if args[0] == "init":
            args = ["init", str(run.project), *args[2:]]
        run.command(*args)
        # Agent workflow checks stay in the audit log, not the teaching listings.
        run.next()
    generated = run.command(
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
    paths = write_synthetic_results(
        run.project, run.project / "robot-jobs", root, respondents=respondents
    )
    truth = json.loads(paths["truth"].read_text())["parameters"]
    run.command(
        "data",
        "import-edsl",
        paths["results"],
        "--design",
        "main",
        "--job-name",
        "main",
        "--assignments",
        paths["assignments"],
        "--name",
        "synthetic",
    )
    # This JSON is now an inspectable output of the native Results importer.
    shutil.copyfile(
        run.project / ".green/data/synthetic/normalized-source.json",
        root / "synthetic-responses.json",
    )
    source = json.loads((root / "synthetic-responses.json").read_text())
    run.next()
    run.command("data", "quality", "synthetic")
    run.next()
    fit = run.command("estimate", "mnl", "--data", "synthetic", "--name", "mnl")
    run.next()
    for kind in ("partworths", "importance", "wtp"):
        run.command(
            "report", "save", "--name", f"mnl_{kind}", "--kind", kind, "--input", "mnl"
        )
        run.next()
    # Follow the final verification recommendation when reports are present.
    run.command(
        "validate",
        "--require-report",
        "partworths",
        "--require-report",
        "importance",
        "--require-report",
        "wtp",
    )
    run.next()
    partworths = run.command("report", "partworths", "mnl")["data"]["partworths"]
    wtp = run.command("report", "wtp", "mnl")["data"]
    run.command("market", "create", "housekeepers")
    offerings = {
        "Basic": {
            "chores": "tidy",
            "reliability": "80_percent",
            "preparation": "30_minutes",
            "remote_help": "with_permission",
            "home_setup": "marked_storage",
            "monthly_price": 199,
        },
        "Private": {
            "chores": "dishes",
            "reliability": "95_percent",
            "preparation": "10_minutes",
            "remote_help": "never",
            "home_setup": "standard",
            "monthly_price": 499,
        },
        "Complete": {
            "chores": "laundry",
            "reliability": "95_percent",
            "preparation": "10_minutes",
            "remote_help": "with_permission",
            "home_setup": "standard",
            "monthly_price": 799,
        },
    }
    for name, values in offerings.items():
        run.command(
            "market",
            "add-product",
            "housekeepers",
            name,
            *[f"{key}={value}" for key, value in values.items()],
        )
    run.next()
    simulations = {
        rule: run.command(
            "market",
            "simulate",
            "mnl",
            "--market",
            "housekeepers",
            "--rule",
            rule,
            "--draws",
            "2000",
            "--seed",
            str(SEED),
        )["data"]["simulation"]
        for rule in ("share", "first-choice", "rfc")
    }
    run.next()
    sensitivity = run.command(
        "market",
        "sensitivity",
        "mnl",
        "--market",
        "housekeepers",
        "--vary",
        "Private.monthly_price",
        "--range",
        "199:799:100",
    )["data"]["sensitivity"]
    run.next()
    optimization = run.command(
        "market",
        "optimize",
        "mnl",
        "--market",
        "housekeepers",
        "--product",
        "Private",
        "--attributes",
        "monthly_price",
        "--maximize",
        "revenue",
    )["data"]["optimization"]
    run.next()
    # Market-definition events occurred after the first verification; certify
    # the final project head as recommended by the state-aware guide.
    run.command(
        "validate",
        "--require-report",
        "partworths",
        "--require-report",
        "importance",
        "--require-report",
        "wtp",
    )
    run.next()
    true_probabilities = np.array(
        [
            softmax(
                [synthetic_utility(profile, person) for profile in offerings.values()]
                + [0.0]
            )
            for person in truth
        ]
    )
    truth_shares = dict(
        zip([*offerings, "__none__"], true_probabilities.mean(axis=0).tolist())
    )
    hb = None
    results = {
        "schema": "green-manual-results-v1",
        "synthetic": True,
        "seed": SEED,
        "n_respondents": respondents,
        "tasks_per_respondent": 12,
        "choice_tasks": len(source["responses"]) // 4,
        "design_summary": generated["data"],
        "diagnostics": fit["data"]["diagnostics"],
        "partworths": partworths,
        "wtp": wtp,
        "offerings": offerings,
        "simulations": simulations,
        "truth_shares": truth_shares,
        "sensitivity": sensitivity,
        "optimization": optimization,
        "hb": hb,
    }
    if with_hb:
        from .manual_inference import run_inference_exercises

        results["advanced"] = run_inference_exercises(run, results)
        results["hb"] = results["advanced"]["hb"]
    from .manual_scenarios import run_scenario_exercises

    results["scenarios"] = run_scenario_exercises(root, results)
    from .manual_validation import run_validation_exercise

    results["validation"] = run_validation_exercise(root, results)
    write_json(root / "results.json", results)
    write_results_tex(root, results)
    return results


def write_results_tex(root, results):
    from .manual_visuals import render_visualizations, visualization_data

    directory = root / "generated"
    directory.mkdir(exist_ok=True)
    truth_path = root / "synthetic-truth.json"
    visuals = visualization_data(
        results, json.loads(truth_path.read_text())["parameters"]
    )
    visuals["source_hashes"] = {
        "results.json": file_hash(root / "results.json"),
        "synthetic-truth.json": file_hash(truth_path),
    }
    visuals["renderer_hashes"] = {
        "green/manual.py": file_hash(Path(__file__)),
        "green/manual_visuals.py": file_hash(
            Path(__file__).with_name("manual_visuals.py")
        ),
    }
    write_json(directory / "visualizations.json", visuals)
    (directory / "visualizations.tex").write_text(
        render_visualizations(visuals), encoding="utf-8"
    )
    if results.get("advanced"):
        from .manual_inference import render_inference

        (directory / "inference.tex").write_text(
            render_inference(results["advanced"]), encoding="utf-8"
        )
    if results.get("scenarios"):
        from .manual_scenarios import render_scenarios

        (directory / "scenarios.tex").write_text(
            render_scenarios(results["scenarios"]), encoding="utf-8"
        )
        write_json(
            directory / "scenario-rendering.json",
            {
                "source_hash": file_hash(root / "results.json"),
                "renderer_hash": file_hash(
                    Path(__file__).with_name("manual_scenarios.py")
                ),
            },
        )
    best = results["optimization"]["best"]
    if results.get("validation"):
        from .manual_validation import render_validation

        (directory / "validation.tex").write_text(
            render_validation(results["validation"]), encoding="utf-8"
        )
        write_json(
            directory / "validation-rendering.json",
            {
                "source_hash": file_hash(root / "results.json"),
                "renderer_hash": file_hash(
                    Path(__file__).with_name("manual_validation.py")
                ),
            },
        )
    lines = [
        r"\section{Results from this build}",
        r"\begin{quote}\textbf{Synthetic teaching data only.} No market-demand claim is supported by these results.\end{quote}",
        f"Green {tex_escape(__version__)} fitted {results['choice_tasks']} choice tasks from {results['n_respondents']} fictional respondents. The random seed is {SEED}.",
        r"\input{generated/visualizations.tex}",
        (
            r"\input{generated/inference.tex}"
            if results.get("advanced")
            else r"\paragraph{Extended inference.} Build with \code{--with-hb} to execute the two-class comparison, 200 respondent-bootstrap fits, and full HB recovery and uncertainty exercises."
        ),
        r"\input{generated/scenarios.tex}" if results.get("scenarios") else "",
        r"\input{generated/validation.tex}" if results.get("validation") else "",
        r"\section{Numerical details behind the figures}",
        r"\subsection{Estimated part-worths}",
        r"\begin{longtable}{llr}\toprule Attribute & Level & Utility \\\midrule\endhead",
    ]
    for row in results["partworths"]:
        lines.append(
            f"{tex_escape(row['dimension'])} & {tex_escape(row['level'])} & {row['estimate']:.3f}"
            + r" \\"
        )
    lines += [
        r"\bottomrule\end{longtable}",
        r"\subsection{Three fictional offers and a status quo}",
        r"\begin{tabular}{lrrrr}\toprule Offer & True DGP & Logit & First choice & RFC \\\midrule",
    ]
    lookup = {
        rule: {row["product"]: row["share"] for row in simulation["products"]}
        for rule, simulation in results["simulations"].items()
    }
    for product, truth in results["truth_shares"].items():
        values = [
            truth,
            *[lookup[rule][product] for rule in ("share", "first-choice", "rfc")],
        ]
        lines.append(
            tex_escape(product)
            + " & "
            + " & ".join(f"{100 * value:.1f}\\%" for value in values)
            + r" \\"
        )
    lines += [
        r"\bottomrule\end{tabular}",
        r"The true DGP column averages the generator's probabilities across its known fictional households. It is not observed market share. Differences from fitted logit reflect sampling error and its homogeneous approximation. RFC is a different choice mechanism, not a guaranteed improvement for data generated by logit.",
        r"\subsection{Price sensitivity of the Private offer}",
        r"Figure~\ref{fig:private-price} shows the complete competitive allocation at each price and the corresponding revenue index.",
        r"Competitor configurations stay fixed. Intermediate prices use interpolated part-worths; this is not a causal estimate from real purchasing data.",
        r"\subsection{Discrete price optimization}",
        f"Among {results['optimization']['n_evaluated']} tested candidate prices, the largest fitted revenue index for Private occurs at "
        + rf"\${best['configuration']['monthly_price']:.0f}/month, with preference share {100 * best['share']:.1f}\% and index {best['objective_value']:.2f}. "
        + "This is price times preference share, not revenue from an actual population or profit. The seven-point sensitivity sweep and three-price optimization use different grids.",
        r"\subsection{Willingness to pay, relative to centered utility}",
        f"The fitted price slope is {results['wtp']['price_slope']:.6f} utility units per monthly dollar.",
        r"\begin{longtable}{llr}\toprule Attribute & Level & Monthly WTP (USD) \\\midrule\endhead",
    ]
    for row in results["wtp"]["wtp"]:
        lines.append(
            f"{tex_escape(row['dimension'])} & {tex_escape(row['level'])} & {row['wtp']:.2f}"
            + r" \\"
        )
    lines += [
        r"\bottomrule\end{longtable}",
        (
            r"The point-estimate tables above describe the original pooled MNL fit. The extended inference figures separately report bootstrap and HB uncertainty."
            if results.get("advanced")
            else r"This fast build uses point-estimate MNL without bootstrap intervals. Missing intervals do not imply certainty. See the inference chapter for the optional full-HB build and respondent bootstrap."
        ),
    ]
    if results["hb"]:
        diagnostic = results["hb"]["diagnostics"]
        sampling = diagnostic["sampling_diagnostics"]
        lines += [
            r"\subsection{Optional hierarchical Bayes run}",
            "Convergence checks passed: " + str(diagnostic["converged"]) + ".",
            r"\begin{tabular}{lr}\toprule Diagnostic & Value \\\midrule",
            f"Maximum rank-normalized $\\widehat R$ & {sampling['rhat_max']:.3f}"
            + r" \\",
            f"Minimum bulk ESS & {sampling['ess_bulk_min']:.1f}" + r" \\",
            f"Minimum tail ESS & {sampling['ess_tail_min']:.1f}" + r" \\",
            r"\bottomrule\end{tabular}",
        ]
        if not diagnostic["converged"]:
            lines.append(
                r"\textbf{Warning: posterior summaries are provisional; this run did not pass the convergence checks.} The build retains the diagnostic evidence and does not certify the HB reports as verified. Inspect the final \texttt{green next} recommendation before further analysis."
            )
    else:
        lines.append(
            r"HB has not been run in this build. Add \texttt{--with-hb} when generating a new output directory to retain actual posterior draws and diagnostics."
        )
    directory = root / "generated"
    directory.mkdir(exist_ok=True)
    (directory / "results.tex").write_text("\n\n".join(lines) + "\n", encoding="utf-8")
    commands = [
        "# Readable command transcript; exact invocations: commands.json",
        "cd MANUAL_DIR",
    ]
    command_cwd = root
    records = json.loads((root / "commands.json").read_text())
    if (root / "advanced-commands.json").exists():
        records += json.loads((root / "advanced-commands.json").read_text())
    for log in (
        root / "scenario-commands.json",
        root / "interaction/commands.json",
        root / "validation/commands.json",
    ):
        if log.exists():
            records += json.loads(log.read_text())
    for record in records:
        args = record["argv"][5:]
        if args == ["next"]:
            continue
        if record["envelope"].get("status") != "ok":
            # Failed attempts remain in the JSON audit, not executable instructions.
            continue
        project = Path(record["argv"][4])
        if args[0] != "init" and project != command_cwd:
            commands.append("cd " + shlex.quote(os.path.relpath(project, command_cwd)))
            command_cwd = project
        relative_args = [
            os.path.relpath(arg, command_cwd)
            if Path(arg).is_absolute() and Path(arg).is_relative_to(root)
            else arg
            for arg in args
        ]
        commands.append(shlex.join(["green", *relative_args]))
        if args[0] == "init":
            commands.append("cd " + shlex.quote(os.path.relpath(project, command_cwd)))
            command_cwd = project
    (directory / "commands.txt").write_text(
        "\n".join(commands) + "\n", encoding="utf-8"
    )


def build_manual(
    output_dir, *, pdf=False, sources_only=False, respondents=120, with_hb=False
):
    root = Path(output_dir).resolve()
    if root.exists():
        raise InvalidInput(
            "Manual output directory must not already exist; choose a new directory.",
            {"path": str(root)},
        )
    if respondents < 24:
        raise InvalidInput("Use at least 24 synthetic respondents.", {})
    if sources_only and with_hb:
        raise InvalidInput("--sources-only cannot be combined with --with-hb.", {})
    if pdf and not shutil.which("pdflatex"):
        raise InvalidInput(
            "PDF building requires pdflatex; omit --pdf to export the manual and example.",
            {},
        )
    if not sources_only:
        try:
            import edsl  # noqa: F401
        except ImportError as exc:
            raise InvalidInput(
                "The executable manual requires Green's fielding extra for native EP Results; "
                "install green[fielding] or use --sources-only.",
                {},
            ) from exc
    root.mkdir(parents=True)
    assets = resources.files("green").joinpath("manual_content")
    for resource in assets.iterdir():
        if resource.is_file():
            (root / resource.name).write_bytes(resource.read_bytes())
    (root / "version.tex").write_text(
        r"\newcommand{\GreenVersion}{" + tex_escape(__version__) + "}\n",
        encoding="utf-8",
    )
    result = (
        None
        if sources_only
        else run_example(root, respondents=respondents, with_hb=with_hb)
    )
    if pdf:
        for _ in range(3):
            compiled = subprocess.run(
                [
                    "pdflatex",
                    "-no-shell-escape",
                    "-interaction=nonstopmode",
                    "-halt-on-error",
                    "manual.tex",
                ],
                cwd=root,
                capture_output=True,
                text=True,
                timeout=180,
            )
            if compiled.returncode:
                raise ValidationFailed(
                    "LaTeX compilation failed; inspect manual.log in the output directory.",
                    {"path": str(root), "tail": compiled.stdout[-3000:]},
                )
    manifest = {
        "schema": "green-manual-build-v1",
        "green_version": __version__,
        "python_version": platform.python_version(),
        "numpy_version": np.__version__,
        "scipy_version": scipy.__version__,
        "pyarrow_version": pyarrow.__version__,
        "generator_hash": file_hash(Path(__file__)),
        "seed": SEED,
        "synthetic": True,
        "sources_only": sources_only,
        "with_hb": with_hb,
        "respondents": respondents,
        "evidence_checked": "2026-09-07",
        "files": {
            str(path.relative_to(root)): file_hash(path)
            for path in sorted(root.rglob("*"))
            if path.is_file()
            and path.suffix
            in {
                ".tex",
                ".json",
                ".jsonl",
                ".parquet",
                ".npz",
                ".txt",
                ".pdf",
                ".bib",
                ".png",
                ".html",
                ".ep",
            }
        },
    }
    write_json(root / "build-manifest.json", manifest)
    return {
        "directory": str(root),
        "pdf": str(root / "manual.pdf") if pdf else None,
        "manifest": str(root / "build-manifest.json"),
        "synthetic": True,
        "example_executed": result is not None,
        "with_hb": with_hb,
        "hb_converged": result["hb"]["diagnostics"]["converged"]
        if result and result["hb"]
        else None,
    }
