"""Data-backed, vector result graphics for the conjoint manual."""

from collections import defaultdict

import numpy as np
from scipy.special import softmax


PRODUCTS = ("Basic", "Private", "Complete", "__none__")
LABELS = ("Basic", "Private", "Complete", "None")
COLORS = ("RobotBlue", "RobotTeal", "RobotOrange", "RobotGray")


def visualization_data(results, truth):
    from .manual import synthetic_utility

    allocations = [{"label": "Known generator", "shares": results["truth_shares"]}]
    for rule, label in (
        ("share", "Pooled logit"),
        ("first-choice", "First choice"),
        ("rfc", "RFC"),
    ):
        allocations.append(
            {
                "label": label,
                "shares": {
                    row["product"]: row["share"]
                    for row in results["simulations"][rule]["products"]
                },
            }
        )
    price_rows = [
        {
            "price": float(row["value"]),
            "private_share": row["share"],
            "revenue_index": float(row["value"]) * row["share"],
            "shares": {p["product"]: p["share"] for p in row["simulation"]["products"]},
        }
        for row in results["sensitivity"]["values"]
    ]
    candidates = [
        {
            "price": float(row["configuration"]["monthly_price"]),
            "private_share": row["share"],
            "revenue_index": row["objective_value"],
        }
        for row in results["optimization"]["top"]
    ]
    groups = defaultdict(list)
    for person in truth:
        probabilities = softmax(
            [
                0.0
                if product == "__none__"
                else synthetic_utility(results["offerings"][product], person)
                for product in PRODUCTS
            ]
        )
        groups[person["segment"]].append(probabilities)
    segments = [
        {
            "segment": name,
            "n": len(rows),
            "shares": dict(zip(PRODUCTS, np.mean(rows, axis=0).tolist())),
        }
        for name, rows in sorted(groups.items())
    ]
    return {
        "schema": "green-manual-visualizations-v1",
        "synthetic": True,
        "allocations": allocations,
        "price_sweep": price_rows,
        "optimization_candidates": candidates,
        "sweep_best": max(price_rows, key=lambda row: row["revenue_index"]),
        "candidate_best": max(candidates, key=lambda row: row["revenue_index"]),
        "known_segments": segments,
        "uncertainty": "Point estimates and known-generator probabilities; no intervals.",
    }


def render_visualizations(data):
    def coordinates(rows):
        return " ".join(f"({x},{y})" for x, y in rows)

    lines = [
        r"\clearpage",
        r"\section{Read the decisions visually}",
        r"These figures use this build's saved results, not illustrative curves. "
        r"All preference shares are conditional on the fictional offers and model; "
        r"none are measured sales. The plotted numbers and input hashes are saved in "
        r"\code{generated/visualizations.json}.",
        r"\definecolor{RobotBlue}{HTML}{4477AA}",
        r"\definecolor{RobotTeal}{HTML}{228877}",
        r"\definecolor{RobotOrange}{HTML}{CC8844}",
        r"\definecolor{RobotGray}{HTML}{777777}",
        r"\subsection{Does the simulation rule change the apparent winner?}",
        r"\begin{figure}[htbp]\centering",
        r"\begin{tikzpicture}\begin{axis}["
        r"width=.80\textwidth,height=6.2cm,xbar stacked,bar width=17pt,"
        r"xmin=0,xmax=100,xtick={0,25,50,75,100},"
        r"xlabel={Preference allocation (\%)},"
        r"symbolic y coords={Known generator,Pooled logit,First choice,RFC},"
        r"ytick=data,y dir=reverse,enlarge y limits=.22,"
        r"tick label style={font=\small},"
        r"legend style={at={(.5,-.25)},anchor=north,draw=none,font=\small},"
        r"legend columns=4,point meta=explicit,"
        r"nodes near coords={\pgfmathprintnumber[fixed,precision=1]{\pgfplotspointmeta}},"
        r"every node near coord/.append style={font=\scriptsize}]",
    ]
    for product, label, color in zip(PRODUCTS, LABELS, COLORS):
        lines += [
            rf"\addplot[fill={color}!60,draw=white] coordinates {{"
            + " ".join(
                f"({100 * r['shares'][product]:.6f},{r['label']}) "
                f"[{100 * r['shares'][product]:.6f}]"
                for r in data["allocations"]
            )
            + "};",
            rf"\addlegendentry{{{label}}}",
        ]
    lines += [
        r"\end{axis}\end{tikzpicture}",
        r"\caption{The same competitive set under four calculations. Each row sums "
        r"to 100\%; None means keeping current arrangements. The known-generator row "
        r"averages the fictional households' true probabilities. The other rows use "
        r"the fitted pooled model.}\label{fig:rule-allocation}\end{figure}",
        r"Read across a row to see where preference is allocated, and down the rows "
        r"to assess sensitivity to the rule. Pooled first choice uses one common "
        r"utility vector, so its concentration on a single offer does not mean all "
        r"households agree. RFC changes the choice mechanism; it is not a confidence "
        r"interval around logit. Exact percentages appear in the table below.",
        r"\clearpage",
        r"\subsection{What is gained and lost by raising Private's price?}",
        r"\begin{figure}[htbp]\centering",
        r"\begin{tikzpicture}\begin{axis}["
        r"width=.92\textwidth,height=6cm,xmin=199,xmax=799,ymin=0,ymax=100,"
        r"xtick={199,399,599,799},xlabel={Private monthly price (USD)},"
        r"ylabel={Preference share (\%)},grid=major,"
        r"legend style={at={(.5,-.23)},anchor=north,draw=none,font=\small},legend columns=4]",
    ]
    for product, label, color, style in zip(
        PRODUCTS, LABELS, COLORS, ("dashed", "solid", "dotted", "dashdotted")
    ):
        lines += [
            rf"\addplot[color={color},thick,{style},mark=*] coordinates {{"
            + coordinates(
                (row["price"], f"{100 * row['shares'][product]:.6f}")
                for row in data["price_sweep"]
            )
            + "};",
            rf"\addlegendentry{{{label}}}",
        ]
    lines += [
        r"\end{axis}\end{tikzpicture}\par\vspace{1cm}",
        r"\begin{tikzpicture}\begin{axis}["
        r"width=.92\textwidth,height=6cm,xmin=199,xmax=799,ymin=0,"
        r"xtick={199,399,599,799},xlabel={Private monthly price (USD)},"
        r"ylabel={Price $\times$ preference share},grid=major,"
        r"legend style={at={(.5,-.23)},anchor=north,draw=none,font=\small},legend columns=2]",
        r"\addplot[color=RobotTeal,thick,mark=*] coordinates {"
        + coordinates(
            (row["price"], f"{row['revenue_index']:.6f}") for row in data["price_sweep"]
        )
        + "};",
        r"\addlegendentry{Seven-price sweep}",
        r"\addplot[only marks,color=RobotBlue,mark=square*,mark size=4pt] coordinates {"
        + coordinates(
            (row["price"], f"{row['revenue_index']:.6f}")
            for row in data["optimization_candidates"]
        )
        + "};",
        r"\addlegendentry{Three optimizer candidates}",
        r"\end{axis}\end{tikzpicture}",
        r"\caption{Top: predicted allocation shifts as only Private's price changes. "
        r"Bottom: the corresponding revenue index. Points are evaluated prices; "
        r"connecting lines are visual guides, not additional evaluated prices. "
        r"No confidence bands were estimated for this baseline fit.}\label{fig:private-price}\end{figure}",
        r"The upper panel shows aggregate substitution, not observed individual "
        r"switching. Basic and Complete keep their prices and features fixed. In the "
        r"pooled logit model, their odds relative to each other (and to None) stay "
        r"fixed as Private's price changes: this is the IIA restriction in action.",
    ]
    best, sweep = data["candidate_best"], data["sweep_best"]
    lines.append(
        rf"The best of the three optimizer candidates is \${best['price']:.0f}/month "
        rf"(index {best['revenue_index']:.2f}); the best of the seven sweep points is "
        rf"\${sweep['price']:.0f}/month (index {sweep['revenue_index']:.2f}). "
        r"These grids answer different questions. Neither establishes an optimum "
        r"over all prices, calibrated revenue, or profit. In particular, maximizing "
        r"preference share alone need not maximize price times share."
    )
    lines += [
        r"\clearpage",
        r"\subsection{Which fictional households prefer which offer?}",
        r"\begin{figure}[htbp]\centering",
        r"\begin{tikzpicture}\begin{axis}["
        r"width=.92\textwidth,height=7cm,ybar,bar width=15pt,"
        r"symbolic x coords={Basic,Private,Complete,None},xtick=data,"
        r"ymin=0,ymax=100,ylabel={Known-generator preference share (\%)},"
        r"enlarge x limits=.18,ymajorgrids=true,"
        r"legend style={at={(.5,-.17)},anchor=north,draw=none,font=\small},legend columns=2,"
        r"nodes near coords={\pgfmathprintnumber[fixed,precision=1]{\pgfplotspointmeta}},"
        r"every node near coord/.append style={font=\scriptsize}]",
    ]
    names = {
        "privacy_sensitive": "Privacy-sensitive",
        "convenience_seeking": "Convenience-seeking",
    }
    for row, color in zip(data["known_segments"], ("RobotOrange", "RobotBlue")):
        lines += [
            rf"\addplot[fill={color}!60,draw={color}] coordinates {{"
            + coordinates(
                (label, f"{100 * row['shares'][product]:.6f}")
                for product, label in zip(PRODUCTS, LABELS)
            )
            + "};",
            rf"\addlegendentry{{{names[row['segment']]} ($n={row['n']}$)}}",
        ]
    lines += [
        r"\end{axis}\end{tikzpicture}",
        r"\caption{Known fictional segments, not estimated segments. Each segment's "
        r"four bars sum to 100\%. Probabilities are evaluated using its households' "
        r"saved true coefficients, without drawing another set of answers.}"
        r"\label{fig:known-segments}\end{figure}",
        r"This comparison illustrates what pooling can hide. The generator gives "
        r"privacy-sensitive households a stronger dislike of approved remote "
        r"assistance, while convenience-seeking households value expanded chores "
        r"more. Private and Complete differ on both dimensions as well as price. "
        r"The bars therefore compare whole bundles; they do not isolate a causal "
        r"privacy effect. These segment names and coefficients come from the "
        r"teaching generator, not from human research or an HB/latent-class fit.",
        r"A human-data counterpart would need estimated subgroup predictions or "
        r"respondent-level model predictions, with suitable uncertainty and a "
        r"defensible grouping. This known-truth chart contains no estimated subgroup "
        r"intervals and must not be presented as their substitute. The extended "
        r"inference exercise, when included, fits household differences separately.",
        r"\clearpage",
    ]
    return "\n\n".join(lines) + "\n"
