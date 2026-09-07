"""Run with the installed wheel's Python from outside the checkout."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile


def run(*args, success=True):
    result = subprocess.run(
        [sys.executable, "-m", "green.cli", *args], text=True, capture_output=True
    )
    assert (result.returncode == 0) == success, result.stderr + result.stdout
    payload = json.loads(result.stdout)
    assert payload["schema_version"] == "1.0"
    return payload


doctor = run("doctor")
assert doctor["data"]["version"] == doctor["data"]["dependencies"]["green"]
assert doctor["data"]["capabilities"]["parquet"]
assert "commands" in {
    path.name for path in Path(doctor["data"]["package_path"]).iterdir()
}
assert run("dimension", "add", success=False)["errors"][0]["code"] == "CLI_USAGE_ERROR"
assert run("docs", "show", "overview")["status"] == "ok"
with tempfile.TemporaryDirectory(prefix="green-wheel-study-") as directory:
    root = Path(directory)
    manual = run("docs", "manual", "--output-dir", str(root / "manual"), "--sources-only")
    assert manual["data"]["example_executed"] is False
    assert (root / "manual/manual.tex").exists()
    assert (root / "manual/housekeeper.json").exists()
    spec = {
        "schema_version": "1.0",
        "study_type": "generic-conjoint",
        "dimensions": [{"name": "brand", "type": "categorical", "levels": ["A", "B"]}],
        "option_none": True,
    }
    source = root / "study.json"
    source.write_text(json.dumps(spec))
    project = root / "project"
    prefix = ["--project-dir", str(project)]
    run(*prefix, "study", "import", str(source))
    run(*prefix, "guide")
    run(
        *prefix,
        "design",
        "generate",
        "--name",
        "main",
        "--seed",
        "42",
        "--alternatives",
        "2",
    )
    run(
        *prefix,
        "simulate",
        "stub",
        "--design",
        "main",
        "--name",
        "responses",
        "--seed",
        "39",
        "--respondents",
        "50",
    )
    for _ in range(8):
        status = run(*prefix, "next")["data"]
        if status["phase"] == "complete":
            break
        action = status["action"]
        assert not action["may_spend_money"]
        run(*action["argv"][1:])
    else:
        raise AssertionError("Installed wheel did not complete its offline workflow")
print(
    "Installed wheel: imports, docs, JSON errors, Parquet and full offline workflow passed."
)
