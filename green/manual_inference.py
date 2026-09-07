"""Executed heterogeneity and uncertainty exercises for the manual."""

import json
from copy import deepcopy
from itertools import permutations

import numpy as np
from scipy.special import softmax

from .inference import load_model_payload
from .schemas import read_table_payload
from .simulation import posterior_samples, utility_matrix, simulate_market
from .store import Store, file_hash, write_json
from .errors import ValidationFailed

SEED = 20260907


def verify_extended_reports(run):
    """Attempt the guide's verification; retain only expected convergence failures."""
    try:
        result = run.command(
            "validate",
            "--require-report",
            "partworths",
            "--require-report",
            "importance",
            "--require-report",
            "wtp",
        )
        run.next()
        return {"passed": True, "data": result["data"]}
    except ValidationFailed:
        errors = run.records[-1]["envelope"].get("errors", [])
        issues = [
            issue
            for error in errors
            for issue in error.get("context", {}).get("issues", [])
        ]
        if not issues or any(
            issue["code"] != "REPORT_MODEL_NOT_CONVERGED" for issue in issues
        ):
            raise
        return {"passed": False, "issues": issues}


def wtp_upgrade_intervals(payload):
    """Form upgrade contrasts and price ratios within each joint bootstrap draw."""
    samples = posterior_samples(payload["posterior"]).mean(axis=1)
    terms = payload["posterior"]["terms"]
    lookup = {(row["dimension"], str(row["level"])): i for i, row in enumerate(terms)}
    indexes = [i for i, row in enumerate(terms) if row["dimension"] == "monthly_price"]
    prices = np.array([float(terms[i]["level"]) for i in indexes])
    centered = prices - prices.mean()
    slopes = samples[:, indexes] @ centered / (centered @ centered)
    stable = np.quantile(slopes, 0.975) < -1e-10 and np.all(np.abs(slopes) > 1e-10)
    points = {
        (row["dimension"], str(row["level"])): row["estimate"]
        for row in payload["coefficients"]
    }
    point_slope = (
        np.array([points["monthly_price", str(terms[i]["level"])] for i in indexes])
        @ centered
        / (centered @ centered)
    )
    rows = []
    for label, dim, before, after in (
        ("Tidying to laundry bundle", "chores", "tidy", "laundry"),
        ("Reliability 80 to 95 percent", "reliability", "80_percent", "95_percent"),
        ("Preparation 30 to 10 minutes", "preparation", "30_minutes", "10_minutes"),
        ("Approved operator to no operator", "remote_help", "with_permission", "never"),
    ):
        draws = (
            -(samples[:, lookup[dim, after]] - samples[:, lookup[dim, before]]) / slopes
            if stable
            else None
        )
        rows.append(
            {
                "label": label,
                "estimate": -(points[dim, after] - points[dim, before]) / point_slope,
                "lower": float(np.quantile(draws, 0.025)) if stable else None,
                "upper": float(np.quantile(draws, 0.975)) if stable else None,
            }
        )
    return {
        "available": bool(stable),
        "rows": rows,
        "draws": len(samples),
        "note": "Joint-draw contrasts divided by each draw's fitted linear price slope.",
    }


def paired_price_uncertainty(payload, offerings, dimensions, prices):
    """Evaluate every candidate using the same joint bootstrap coefficient draw."""
    posterior = payload["posterior"]
    samples = posterior_samples(posterior)
    revenues = []
    for price in prices:
        products = deepcopy(offerings)
        products["Private"]["monthly_price"] = price
        products["__none__"] = {}
        matrix = utility_matrix(posterior["terms"], products, dimensions)
        probabilities = softmax(samples @ matrix.T, axis=-1).mean(axis=1)
        revenues.append(price * probabilities[:, list(products).index("Private")])
    revenues = np.asarray(revenues).T
    left, right = prices.index(499), prices.index(599)
    differences = revenues[:, right] - revenues[:, left]
    winners = np.argmax(revenues, axis=1)
    return {
        "kind": "bootstrap-percentile",
        "draws": len(samples),
        "prices": prices,
        "revenue_draws": revenues.tolist(),
        "intervals": np.quantile(revenues, [0.025, 0.975], axis=0).T.tolist(),
        "comparison": "599 minus 499 monthly dollars",
        "difference_interval": np.quantile(differences, [0.025, 0.975]).tolist(),
        "fraction_599_better": float(np.mean(differences > 0)),
        "winner_frequencies": [
            {"price": price, "fraction": float(np.mean(winners == i))}
            for i, price in enumerate(prices)
        ],
    }


def class_recovery(payload, membership, truth, offerings, dimensions):
    grouped = {}
    for row in payload["class_coefficients"]:
        grouped.setdefault(row["class"], []).append(row)
    classes = []
    for class_id, rows in sorted(grouped.items()):
        coefficients = {
            (row["dimension"], str(row["level"])): row["estimate"] for row in rows
        }
        classes.append(
            {
                "class": class_id,
                "weight": rows[0]["class_weight"],
                "privacy_contrast": coefficients["remote_help", "never"]
                - coefficients["remote_help", "with_permission"],
                "chore_contrast": coefficients["chores", "laundry"]
                - coefficients["chores", "tidy"],
                "simulation": simulate_market(
                    {
                        "coefficients": payload["coefficients"],
                        "class_coefficients": rows,
                    },
                    {"products": offerings},
                    dimensions=dimensions,
                ),
            }
        )
    actual = {person["respondent_id"]: person["segment"] for person in truth}
    assigned = {
        row["respondent_id"]: row["class"] for row in membership if row["assigned"]
    }
    labels = sorted(set(actual.values()))
    # Label switching is arbitrary. Align only for this post-fit recovery audit.
    matches = [
        (
            sum(
                actual[rid] == dict(zip(sorted(grouped), order))[class_id]
                for rid, class_id in assigned.items()
            ),
            order,
        )
        for order in permutations(labels)
    ]
    correct, order = max(matches)
    cells = [
        {
            "segment": segment,
            "class": class_id,
            "count": sum(
                actual[rid] == segment and value == class_id
                for rid, value in assigned.items()
            ),
        }
        for segment in labels
        for class_id in sorted(grouped)
    ]
    return {
        "classes": classes,
        "cross_tab": cells,
        "label_swap_agreement": correct / len(assigned),
        "alignment": dict(zip(sorted(grouped), order)),
        "note": "Truth used only after fitting; descriptive in-sample recovery, not validation.",
    }


def hb_recovery(payload, truth):
    posterior = payload["posterior"]
    terms = {
        (row["dimension"], str(row["level"])): i
        for i, row in enumerate(posterior["terms"])
    }
    draws = posterior_samples(posterior)
    contrast = (
        draws[:, :, terms["remote_help", "never"]]
        - draws[:, :, terms["remote_help", "with_permission"]]
    )
    lookup = {person["respondent_id"]: person for person in truth}
    rows = []
    for i, rid in enumerate(posterior["respondent_ids"]):
        person = lookup[rid]
        rows.append(
            {
                "respondent_id": rid,
                "segment": person["segment"],
                "truth": -person["remote_help"],
                "estimate": float(contrast[:, i].mean()),
                "lower": float(np.quantile(contrast[:, i], 0.025)),
                "upper": float(np.quantile(contrast[:, i], 0.975)),
            }
        )
    return {
        "contrast": "No remote operator minus approved remote assistance",
        "rows": rows,
        "rmse": float(
            np.sqrt(np.mean([(r["estimate"] - r["truth"]) ** 2 for r in rows]))
        ),
        "truth_in_interval_fraction": float(
            np.mean([r["lower"] <= r["truth"] <= r["upper"] for r in rows])
        ),
    }


def run_inference_exercises(run, base, *, reuse_hb=False):
    """CLI-backed exercises; the truth file is opened only after all model fits."""

    def finish_model(name, converged=True):
        for kind in ("partworths", "importance", "wtp"):
            if f"{name}_{kind}" in Store(run.project).state()["reports"]:
                continue
            run.command(
                "report",
                "save",
                "--name",
                f"{name}_{kind}",
                "--kind",
                kind,
                "--input",
                name,
            )
            run.next()
        models = Store(run.project).state()["models"]
        all_converged = all(
            json.loads(
                (run.project / model["path"] / "diagnostics.json").read_text()
            ).get("converged", True)
            for model in models.values()
        )
        # Project-wide verification also checks retained provisional reports.
        # Keep them visible instead of deleting them to make validation pass.
        if converged and all_converged:
            run.command(
                "validate",
                "--require-report",
                "partworths",
                "--require-report",
                "importance",
                "--require-report",
                "wtp",
            )
        else:
            run.command("report", "list")
        run.next()

    if reuse_hb:
        diagnostic = run.command("estimate", "diagnose", "hb")["data"]["diagnostics"]
        finish_model("hb", diagnostic["converged"])
    if reuse_hb and "mnl_bootstrap" in Store(run.project).state()["models"]:
        boot = run.command("estimate", "diagnose", "mnl_bootstrap")
    else:
        boot = run.command(
            "estimate",
            "mnl",
            "--data",
            "synthetic",
            "--name",
            "mnl_bootstrap",
            "--bootstrap",
            "200",
            "--seed",
            str(SEED),
        )
    run.next()
    finish_model("mnl_bootstrap")
    bootstrap = {
        "diagnostics": boot["data"]["diagnostics"],
        "simulation": run.command(
            "market", "simulate", "mnl_bootstrap", "--market", "housekeepers"
        )["data"]["simulation"],
        "wtp": run.command("report", "wtp", "mnl_bootstrap")["data"],
        "sensitivity": run.command(
            "market",
            "sensitivity",
            "mnl_bootstrap",
            "--market",
            "housekeepers",
            "--vary",
            "Private.monthly_price",
            "--range",
            "199:799:100",
        )["data"]["sensitivity"],
    }
    run.next()
    starts = []
    for name, seed in (("lc2", SEED), ("lc2_restart", SEED + 1)):
        fit = run.command(
            "estimate",
            "latent-class",
            "--data",
            "synthetic",
            "--name",
            name,
            "--classes",
            "2",
            "--iterations",
            "500",
            "--seed",
            str(seed),
        )
        run.next()
        diagnostic = fit["data"]["diagnostics"]
        starts.append({"name": name, "seed": seed, "diagnostics": diagnostic})
        finish_model(name, diagnostic["converged"])
    # No truth labels are consulted when choosing the fitted likelihood solution.
    selected = max(
        starts,
        key=lambda row: (
            row["diagnostics"]["converged"],
            row["diagnostics"]["log_likelihood"],
        ),
    )
    latent = {
        "starts": starts,
        "selected": selected["name"],
        "diagnostics": selected["diagnostics"],
        "simulation": run.command(
            "market", "simulate", selected["name"], "--market", "housekeepers"
        )["data"]["simulation"],
    }
    run.next()
    if not reuse_hb:
        run.command(
            "estimate",
            "hb",
            "--data",
            "synthetic",
            "--name",
            "hb",
            "--chains",
            "4",
            "--warmup",
            "1000",
            "--iterations",
            "2000",
            "--seed",
            str(SEED),
        )
        run.next()
    hb = {
        "diagnostics": run.command("estimate", "diagnose", "hb")["data"]["diagnostics"],
        "simulation": run.command(
            "market",
            "simulate",
            "hb",
            "--market",
            "housekeepers",
            "--uncertainty-draws",
            "200",
        )["data"]["simulation"],
        "wtp": run.command("report", "wtp", "hb")["data"],
    }
    finish_model("hb", hb["diagnostics"]["converged"])

    truth = json.loads((run.root / "synthetic-truth.json").read_text())["parameters"]
    store = Store(run.project)
    models = store.state()["models"]
    boot_payload = load_model_payload(store, models["mnl_bootstrap"])
    lc_payload = load_model_payload(store, models[selected["name"]])
    dimensions = models["mnl_bootstrap"]["definition"]["dimensions"]
    membership = read_table_payload(
        store.root / models[selected["name"]]["path"] / "class_membership.parquet",
        row_key="class_membership",
    )["class_membership"]
    latent["recovery"] = class_recovery(
        lc_payload, membership, truth, base["offerings"], dimensions
    )
    bootstrap["paired_prices"] = paired_price_uncertainty(
        boot_payload, base["offerings"], dimensions, [199, 299, 399, 499, 599, 699, 799]
    )
    bootstrap["wtp_upgrades"] = wtp_upgrade_intervals(boot_payload)
    hb["recovery"] = hb_recovery(load_model_payload(store, models["hb"]), truth)
    advanced = {
        "schema": "green-manual-inference-v1",
        "synthetic": True,
        "bootstrap": bootstrap,
        "latent_class": latent,
        "hb": hb,
        "source_hashes": {
            "synthetic-results.ep": file_hash(run.root / "synthetic-results.ep"),
            "synthetic-truth.json": file_hash(run.root / "synthetic-truth.json"),
        },
    }
    advanced["verification"] = verify_extended_reports(run)
    write_json(run.root / "inference-results.json", advanced)
    return advanced


def render_inference(advanced):
    """Render only quantities computed from saved fits and joint draws."""
    hb, boot, lc = (advanced[key] for key in ("hb", "bootstrap", "latent_class"))
    converged = hb["diagnostics"]["converged"]
    sampling = hb["diagnostics"]["sampling_diagnostics"]
    recovery = lc["recovery"]
    pair = boot["paired_prices"]
    lines = [
        r"\clearpage\section{Estimated heterogeneity and uncertainty}",
        r"This extended run fits the same EP-derived response data without supplying "
        r"true segment labels or coefficients. All values below are from "
        r"\code{inference-results.json}. Recovery checks consult the truth file "
        r"only after estimation. They are not held-out predictive validation.",
    ]
    if not converged:
        lines.append(
            r"\begin{quote}\textbf{HB is provisional in this build.} "
            rf"The largest $\widehat R$ is {sampling['rhat_max']:.3f}; "
            rf"minimum bulk and tail ESS are {sampling['ess_bulk_min']:.0f} and "
            rf"{sampling['ess_tail_min']:.0f}. Required thresholds are "
            r"$\widehat R\leq1.01$ and both ESS values at least 400. "
            r"Do not treat the HB estimates or intervals as certified. "
            r"The bootstrap results are a separate inference calculation.\end{quote}"
        )
    lines += [
        r"\subsection{Do fitted classes recover the invented household groups?}",
        r"We request two classes as a teaching exercise, not because an automatic "
        r"criterion established that two is correct. Two seeded starts are compared "
        r"using convergence and fitted log likelihood, never agreement with truth.",
        r"\begin{tabular}{lrrr}\toprule Start & Seed & Log likelihood & Converged\\\midrule",
    ]
    for start in lc["starts"]:
        lines.append(
            rf"\code{{{start['name']}}} & {start['seed']} & "
            rf"{start['diagnostics']['log_likelihood']:.2f} & "
            + ("Yes" if start["diagnostics"]["converged"] else "No")
            + r" \\"
        )
    lines += [
        r"\bottomrule\end{tabular}",
        rf"Selected fit: \code{{{lc['selected']}}}. "
        r"The following contrasts summarize what the fitted classes value. "
        r"A positive privacy contrast favors no remote operator over approved "
        r"remote assistance; the chore contrast compares the laundry bundle with tidying.",
        r"\begin{tabular}{lrrr}\toprule Class & Fitted weight & Privacy contrast & Chore contrast\\\midrule",
    ]
    for row in recovery["classes"]:
        lines.append(
            rf"{row['class']} & {100 * row['weight']:.1f}\% & "
            rf"{row['privacy_contrast']:.3f} & {row['chore_contrast']:.3f} \\"
        )
    lines += [
        r"\bottomrule\end{tabular}",
        r"To audit recovery, assign each household to its largest fitted membership "
        r"probability, then cross-tabulate against the generator label:",
        r"\begin{tabular}{lrr}\toprule Known generator group & Assigned class 1 & Assigned class 2\\\midrule",
    ]
    for segment, label in (
        ("privacy_sensitive", "Privacy-sensitive"),
        ("convenience_seeking", "Convenience-seeking"),
    ):
        counts = [
            row["count"] for row in recovery["cross_tab"] if row["segment"] == segment
        ]
        lines.append(label + " & " + " & ".join(map(str, counts)) + r" \\")
    lines += [
        r"\bottomrule\end{tabular}",
        rf"After allowing the two arbitrary class numbers to swap, agreement is "
        rf"{100 * recovery['label_swap_agreement']:.1f}\%. "
        r"This descriptive score is not an out-of-sample accuracy claim, and "
        r"hard assignment hides uncertain membership. A fitted class need not "
        r"correspond to either invented segment. Two starts do not guarantee a "
        r"global likelihood maximum.",
        r"\clearpage\subsection{How much does model choice change the market picture?}",
        r"\begin{figure}[htbp]\centering",
        r"\begin{tikzpicture}\begin{axis}[width=.92\textwidth,height=8cm,"
        r"xmin=-.5,xmax=3.5,ymin=0,ymax=100,xtick={0,1,2,3},"
        r"xticklabels={Basic,Private,Complete,None},ylabel={Preference share (\%)},"
        r"ymajorgrids=true,legend style={at={(.5,-.17)},anchor=north,font=\small,draw=none},legend columns=1]",
    ]
    products = ("Basic", "Private", "Complete", "__none__")
    models = [
        ("MNL with bootstrap", boot["simulation"], "RobotBlue", "*", -0.15),
        ("Two-class model", lc["simulation"], "RobotOrange", "triangle*", 0),
        (
            "HB" + (" (provisional)" if not converged else ""),
            hb["simulation"],
            "RobotTeal",
            "square*",
            0.15,
        ),
    ]
    for label, simulation, color, mark, offset in models:
        rows = {row["product"]: row for row in simulation["products"]}
        coords = " ".join(
            f"({i + offset},{100 * rows[product]['share']:.6f})"
            for i, product in enumerate(products)
        )
        lines += [
            rf"\addplot[only marks,color={color},mark={mark}] coordinates {{{coords}}};",
            rf"\addlegendentry{{{label}}}",
        ]
        for i, product in enumerate(products):
            row = rows[product]
            if row.get("ci_lower") is not None:
                lines.append(
                    rf"\addplot[color={color},thick,forget plot] coordinates "
                    rf"{{({i + offset},{100 * row['ci_lower']:.6f}) ({i + offset},{100 * row['ci_upper']:.6f})}};"
                )
    lines += [
        r"\end{axis}\end{tikzpicture}",
        r"\caption{The same offers under three fitted models. MNL bars are 95\% "
        r"respondent-bootstrap percentile intervals; HB bars are 95\% posterior "
        r"intervals conditional on the fitted respondent panel, using 200 joint "
        r"draws spread across chains. The latent-class fit has no interval here. "
        + (r"HB has not passed convergence checks." if not converged else "")
        + r"}\label{fig:inferred-shares}\end{figure}",
        r"Compare both the centers and the inferential assumptions. Interval overlap "
        r"is not a formal test of equal predictions. Neither type of interval "
        r"accounts for the hypothetical offers being misunderstood, biased recruitment, "
        r"or preference shares failing to translate into purchases.",
        r"\clearpage\subsection{Is the price recommendation stable?}",
        r"Each bootstrap draw evaluates all seven prices with the same fitted "
        r"coefficients. The following chart counts which price maximizes the "
        r"revenue index within each resampled study:",
        r"\begin{figure}[htbp]\centering",
        r"\begin{tikzpicture}\begin{axis}[width=.92\textwidth,height=6cm,ybar,"
        r"bar width=17pt,ymin=0,ymax=100,xtick=data,"
        r"xlabel={Private monthly price (USD)},ylabel={Bootstrap wins (\%)},"
        r"ymajorgrids=true,enlarge x limits=.12]",
        r"\addplot[fill=RobotBlue!65,draw=RobotBlue] coordinates {"
        + " ".join(
            f"({row['price']},{100 * row['fraction']:.6f})"
            for row in pair["winner_frequencies"]
        )
        + "};",
        r"\end{axis}\end{tikzpicture}",
        r"\caption{Selection frequency across 200 whole-respondent bootstrap "
        r"samples on the seven-price grid. These frequencies are not posterior "
        r"probabilities that a price is optimal, nor selection-adjusted guarantees.}"
        r"\label{fig:price-stability}\end{figure}",
        rf"For the specific comparison \$599 versus \$499, the 95\% percentile "
        r"interval for the \emph{paired revenue-index difference} (599 minus 499) "
        rf"is [{pair['difference_interval'][0]:.2f}, {pair['difference_interval'][1]:.2f}]. "
        rf"The higher price wins in {100 * pair['fraction_599_better']:.1f}\% of bootstrap samples. "
        r"We subtract within draws, not between separately calculated interval "
        r"endpoints. This exploratory neighboring-price comparison is not adjusted "
        r"for having examined the full price curve.",
    ]
    if pair["difference_interval"][0] <= 0 <= pair["difference_interval"][1]:
        lines.append(
            r"The interval spans zero: this run does not clearly distinguish "
            r"the two prices on the revenue-index criterion. Avoid presenting "
            r"the point-estimate winner as a uniquely supported launch price."
        )
    lines += [
        r"\subsection{Uncertainty in willingness to pay for upgrades}",
        r"These are level-to-level upgrades, not WTP relative to an attribute's "
        r"centered average. For every joint bootstrap draw, subtract the two level "
        r"utilities and divide by that draw's negative fitted price slope.",
    ]
    upgrades = boot["wtp_upgrades"]
    if upgrades["available"]:
        lines.append(
            r"\begin{longtable}{p{.48\textwidth}rr}\toprule Upgrade & Monthly USD & 95\% interval\\\midrule\endhead"
        )
        for row in upgrades["rows"]:
            lines.append(
                rf"{row['label']} & {row['estimate']:.1f} & [{row['lower']:.1f}, {row['upper']:.1f}] \\"
            )
        lines.append(r"\bottomrule\end{longtable}")
    else:
        lines.append(
            r"WTP intervals are withheld because the fitted price slope "
            r"is insufficiently separated from zero."
        )
    lines += [
        r"The command \code{green report wtp mnl_bootstrap} supplies centered "
        r"level summaries. The upgrade intervals above are derived from its saved "
        r"joint coefficient draws, not by subtracting the report's interval endpoints. "
        r"The slope summarizes the three price part-worths; this approximation "
        r"does not make WTP a binding payment commitment.",
        r"\clearpage\subsection{Can HB recover individual privacy preferences?}",
        r"The horizontal axis below is a household's known privacy contrast "
        r"(no operator minus approved operator). The vertical axis is its estimated "
        r"posterior mean. The diagonal would represent exact recovery.",
        r"\begin{figure}[htbp]\centering",
        r"\begin{tikzpicture}\begin{axis}[width=.85\textwidth,height=7cm,"
        r"xlabel={Known privacy contrast},ylabel={HB posterior mean},"
        r"grid=major,legend style={at={(.5,-.2)},anchor=north,draw=none,font=\small},legend columns=2]",
    ]
    all_values = [
        r[key] for r in hb["recovery"]["rows"] for key in ("truth", "estimate")
    ]
    lo, hi = min(all_values), max(all_values)
    lines.append(
        rf"\addplot[black,dashed,forget plot] coordinates {{({lo},{lo}) ({hi},{hi})}};"
    )
    for segment, label, color in (
        ("privacy_sensitive", "Known privacy-sensitive", "RobotBlue"),
        ("convenience_seeking", "Known convenience-seeking", "RobotOrange"),
    ):
        coords = " ".join(
            f"({row['truth']:.6f},{row['estimate']:.6f})"
            for row in hb["recovery"]["rows"]
            if row["segment"] == segment
        )
        lines += [
            rf"\addplot[only marks,mark=*,mark size=1.5pt,color={color}] coordinates {{{coords}}};",
            rf"\addlegendentry{{{label}}}",
        ]
    lines += [
        r"\end{axis}\end{tikzpicture}",
        r"\caption{Individual recovery in one synthetic panel. Colors reveal the "
        r"generator's labels only after fitting; they were not supplied to HB. "
        + (
            r"The HB posterior means remain provisional because diagnostics failed."
            if not converged
            else ""
        )
        + r"}\label{fig:hb-recovery}\end{figure}",
        rf"The contrast RMSE is {hb['recovery']['rmse']:.3f}. "
        r"With only 12 answers per household, partial pooling trades noisy individual "
        r"fits for shrinkage. The Gaussian hierarchy need not recreate the "
        r"generator's two groups. This is a recovery illustration, not evidence "
        r"of reliable individual segmentation or repeated-sampling coverage.",
        r"\clearpage",
    ]
    return "\n\n".join(lines) + "\n"
