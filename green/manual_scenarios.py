"""Local, auditable interaction and competitive-set exercises for the manual."""

from copy import deepcopy
import json
from pathlib import Path

import numpy as np

from .inference import load_model_payload
from .simulation import utility_matrix
from .store import Store, file_hash, write_json


def reliability_contrasts(payload, dimensions, reference):
    """Use complete profile predictions: interaction cell coefficients are not effects."""
    products = {
        f"{chore}:{reliability}": {
            **reference,
            "chores": chore,
            "reliability": reliability,
        }
        for chore in ("tidy", "dishes", "laundry")
        for reliability in ("80_percent", "95_percent")
    }
    terms = payload["coefficients"]
    utilities = utility_matrix(terms, products, dimensions) @ np.array(
        [term["estimate"] for term in terms]
    )
    return (utilities.reshape(3, 2)[:, 1] - utilities.reshape(3, 2)[:, 0]).tolist()


def run_interaction_exercise(root, base):
    from .manual import ExampleRun, SEED, setup_commands, write_synthetic_results
    from .manual_inference import verify_extended_reports

    directory = root / "interaction"
    directory.mkdir()  # Existing exercises must never be silently overwritten.
    run = ExampleRun(directory)
    for args in setup_commands((root / "02-setup.tex").read_text()):
        if args[0] == "init":
            args = ["init", str(run.project), *args[2:]]
        run.command(*args)
        run.next()
    run.command("interaction", "add", "chores", "reliability")
    run.next()
    run.command("validate")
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
        run.project,
        run.project / "robot-jobs",
        directory,
        respondents=base["n_respondents"],
        laundry_reliability=1.2,
    )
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
        "synthetic_interaction",
    )
    run.next()
    run.command("data", "quality", "synthetic_interaction")
    run.next()
    fitted = run.command(
        "estimate",
        "mnl",
        "--data",
        "synthetic_interaction",
        "--name",
        "mnl_interaction",
    )["data"]
    run.next()
    run.command("estimate", "diagnose", "mnl_interaction")
    for kind in ("partworths", "importance", "wtp"):
        run.command(
            "report",
            "save",
            "--name",
            f"interaction_{kind}",
            "--kind",
            kind,
            "--input",
            "mnl_interaction",
        )
        run.next()
    verification = verify_extended_reports(run)
    store = Store(run.project)
    model = store.state()["models"]["mnl_interaction"]
    payload = load_model_payload(store, model)
    contrasts = reliability_contrasts(
        payload, model["definition"]["dimensions"], base["offerings"]["Private"]
    )
    truth = json.loads(paths["truth"].read_text())["parameters"]
    average = float(np.mean([row["reliability"] for row in truth]))
    result = {
        "diagnostics": fitted["diagnostics"],
        "verification": verification,
        "laundry_reliability_bonus": 1.2,
        "chores": ["tidy", "dishes", "laundry"],
        "true_mean_contrasts": [average, average, average + 1.2],
        "fitted_contrasts": contrasts,
        "difference_in_differences": contrasts[2] - contrasts[0],
        "source_hashes": {path.name: file_hash(path) for path in paths.values()},
    }
    write_json(directory / "results.json", result)
    return result


def run_competitive_exercise(root, base):
    from .manual import ExampleRun
    from .manual_inference import verify_extended_reports

    run = ExampleRun(root, "scenario-commands.json")
    definitions = {"housekeepers": deepcopy(base["offerings"])}
    run.command("market", "clone", "housekeepers", "rival_price_cut")
    run.command(
        "market", "update-product", "rival_price_cut", "Complete", "monthly_price=599"
    )
    definitions["rival_price_cut"] = deepcopy(base["offerings"])
    definitions["rival_price_cut"]["Complete"]["monthly_price"] = 599
    run.next()
    run.command("market", "clone", "housekeepers", "identical_entrant")
    run.command(
        "market",
        "add-product",
        "identical_entrant",
        "Twin",
        *[f"{key}={value}" for key, value in base["offerings"]["Private"].items()],
    )
    definitions["identical_entrant"] = {
        **deepcopy(base["offerings"]),
        "Twin": deepcopy(base["offerings"]["Private"]),
    }
    run.next()
    # remove-product requires explicit --force approval. Construct a fresh set instead.
    run.command("market", "create", "without_private")
    definitions["without_private"] = {
        name: deepcopy(values)
        for name, values in base["offerings"].items()
        if name != "Private"
    }
    for name, values in definitions["without_private"].items():
        run.command(
            "market",
            "add-product",
            "without_private",
            name,
            *[f"{key}={value}" for key, value in values.items()],
        )
    run.next()
    models = ["mnl"]
    if base.get("advanced"):
        models.append(base["advanced"]["latent_class"]["selected"])
    simulations = {}
    for model in models:
        simulations[model] = {}
        for market in definitions:
            simulations[model][market] = run.command(
                "market", "simulate", model, "--market", market, "--rule", "share"
            )["data"]["simulation"]
            run.next()
    return {
        "definitions": definitions,
        "simulations": simulations,
        "verification": verify_extended_reports(run),
    }


def run_scenario_exercises(root, base):
    competitive = run_competitive_exercise(root, base)
    result = {
        "schema": "green-manual-scenarios-v1",
        "synthetic": True,
        "competitive": competitive,
        "interaction": run_interaction_exercise(root, base),
        "generator_hash": file_hash(Path(__file__)),
    }
    write_json(root / "scenario-results.json", result)
    return result


def render_scenarios(results):
    from .manual import tex_escape

    interaction = results["interaction"]
    lines = [
        r"\clearpage\section{Recovering a chores--reliability interaction}",
        r"This separate synthetic panel adds 1.2 utility units only for laundry at 95\% reliability. It does not replace the original responses. The lines compare the known mean household reliability contrast with complete-profile contrasts from the interaction MNL fit; they are not confidence bands.",
        r"\par\begin{figure}[htbp]\centering\begin{tikzpicture}",
        r"\begin{axis}[width=.9\textwidth,height=6.5cm,xtick={0,1,2},xticklabels={Tidy,Dishes,Laundry},ylabel={Utility gain: 80 to 95 percent},legend style={at={(.02,.98)},anchor=north west},grid=major]",
    ]
    for values, style, label in (
        (
            interaction["true_mean_contrasts"],
            "RobotTeal,dashed,mark=square*,mark options={solid,fill=RobotTeal,draw=RobotTeal}",
            "Known mean",
        ),
        (
            interaction["fitted_contrasts"],
            "RobotBlue,mark=*,mark options={fill=RobotBlue,draw=RobotBlue}",
            "Fitted pooled interaction",
        ),
    ):
        coords = " ".join(f"({i},{value:.6f})" for i, value in enumerate(values))
        lines += [
            rf"\addplot+[{style},thick] coordinates {{{coords}}};",
            rf"\addlegendentry{{{label}}}",
        ]
    lines += [
        r"\end{axis}\end{tikzpicture}",
        r"\caption{Reliability is more valuable for the laundry bundle in this invented population. Pooled estimation still approximates heterogeneous household preferences.}\end{figure}",
        r"\begin{tabular}{lrr}\toprule Chores & Known mean gain & Fitted gain\\\midrule",
    ]
    for chore, truth, estimate in zip(
        interaction["chores"],
        interaction["true_mean_contrasts"],
        interaction["fitted_contrasts"],
    ):
        lines.append(f"{chore.title()} & {truth:.3f} & {estimate:.3f}" + r"\\")
    lines += [
        r"\bottomrule\end{tabular}\par\medskip",
        f"The fitted laundry-minus-tidy difference in reliability gains is {interaction['difference_in_differences']:.3f}, versus an invented value of 1.200. Optimizer convergence: {interaction['diagnostics']['converged']}. No interaction bootstrap or significance test was run. Finite sampling and pooled-model misspecification both affect recovery.",
        r"\clearpage\section{Competition changes the choice set}",
        r"Every scenario holds fitted preferences fixed. Only the listed competitor configuration changes. These are point predictions, not observed switching flows, demand forecasts, or uncertainty intervals.",
    ]
    labels = {
        "housekeepers": "Baseline",
        "rival_price_cut": "Rival cut",
        "identical_entrant": "Twin enters",
        "without_private": "Private exits",
    }
    colors = ["RobotBlue", "RobotTeal", "RobotOrange", "violet!65", "RobotGray"]
    simulations = results["competitive"]["simulations"]
    for model in sorted(simulations, key=lambda name: (name != "mnl", name)):
        scenarios = simulations[model]
        lines += [
            rf"\subsection{{{tex_escape(model)}: scenario allocation}}",
            r"\begin{tikzpicture}\begin{axis}[xbar stacked,width=.88\textwidth,height=5.5cm,xmin=0,xmax=100,xlabel={Preference share (percent)},ytick={0,1,2,3},yticklabels={Baseline,Rival cut,Twin enters,Private exits},y dir=reverse,bar width=14pt,legend style={at={(.5,-.28)},anchor=north,legend columns=3},enlarge y limits=.2]",
        ]
        lookups = {
            market: {row["product"]: row["share"] for row in simulation["products"]}
            for market, simulation in scenarios.items()
        }
        for product, color in zip(
            ("Basic", "Private", "Complete", "Twin", "__none__"), colors
        ):
            coords = " ".join(
                f"({100 * lookups[market].get(product, 0):.6f},{i})"
                for i, market in enumerate(labels)
            )
            lines += [
                rf"\addplot+[fill={color},draw=white] coordinates {{{coords}}};",
                rf"\addlegendentry{{{'None' if product == '__none__' else product}}}",
            ]
        lines += [
            r"\end{axis}\end{tikzpicture}\par\medskip",
            r"\begin{tabular}{lrrrrr}\toprule Scenario & Basic & Private & Complete & Twin & None\\\midrule",
        ]
        for market, label in labels.items():
            values = [
                100 * lookups[market].get(p, 0)
                for p in ("Basic", "Private", "Complete", "Twin", "__none__")
            ]
            lines.append(
                label + " & " + " & ".join(f"{value:.1f}" for value in values) + r"\\"
            )
        lines += [r"\bottomrule\end{tabular}\par\medskip"]
        baseline, twin = lookups["housekeepers"], lookups["identical_entrant"]
        lines.append(
            f"Basic/Complete odds: {baseline['Basic'] / baseline['Complete']:.3f} before entry, "
            f"{twin['Basic'] / twin['Complete']:.3f} after entry. "
            f"Private and Twin together receive {100 * (twin['Private'] + twin['Twin']):.1f}\\% after entry, "
            f"versus Private's original {100 * baseline['Private']:.1f}\\%."
        )
        lines.append(r"\clearpage")
    lines += [
        r"The pooled model preserves relative odds between unchanged alternatives. The optional class mixture can change aggregate odds because class-specific denominators change by different amounts; each class still obeys logit's IIA assumption. Neither specification learns similarity merely from naming a product Twin.",
        r"The original market and all fitted models are preserved. Scenario definitions and CLI predictions are archived in \code{scenario-results.json}; the interaction project, EP Results and separate command log live under \code{interaction/}.",
    ]
    return "\n".join(lines) + "\n"
