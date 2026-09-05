"""Conjoint presentation helpers, also embedded in standalone fielding scripts."""


def conjoint_presentation(alternatives, dimensions, metadata):
    """Return short answer labels and a Markdown attribute comparison table."""
    import html
    import re

    def cell(value):
        text = html.escape(str(value), quote=False)
        text = re.sub(r"([\\`*_{}\[\]()#!])", r"\\\1", text)
        return text.replace("|", "&#124;").replace("\r\n", "\n").replace("\r", "\n").replace("\n", "<br>")

    def letter(index):
        label = ""
        while index >= 0:
            label = chr(65 + index % 26) + label
            index = index // 26 - 1
        return label

    labels = []
    profiles = []
    for alternative in alternatives:
        if alternative.get("is_none"):
            labels.append("None of these")
        else:
            label = letter(len(profiles))
            labels.append(label)
            profiles.append((label, alternative))

    rows = [["Attribute", *[label for label, _ in profiles]]]
    for dimension in dimensions:
        meta = metadata.get(dimension) or {}
        row = [meta.get("label") or dimension.replace("_", " ")]
        for _, alternative in profiles:
            value = alternative.get(dimension)
            level_labels = meta.get("level_labels") or {}
            if value is None:
                value = "—"
            elif value in level_labels or str(value) in level_labels:
                value = level_labels.get(value, level_labels.get(str(value)))
            elif meta.get("type") == "continuous":
                try:
                    number = float(value)
                except (TypeError, ValueError):
                    pass
                else:
                    unit = str(meta.get("unit") or "").strip()
                    value = f"${number:.2f}" if unit.upper() == "USD" else f"{number:g} {unit}".strip()
            row.append(value)
        rows.append(row)
    lines = ["| " + " | ".join(cell(value) for value in row) + " |" for row in rows]
    lines.insert(1, "| " + " | ".join("---" for _ in rows[0]) + " |")
    return labels, "\n".join(lines)
