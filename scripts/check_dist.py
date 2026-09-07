"""Reject generated study files and check source-distribution completeness."""

from pathlib import Path
import sys
import tarfile
import zipfile

directory = Path(sys.argv[1])
wheels = list(directory.glob("*.whl"))
sources = list(directory.glob("*.tar.gz"))
assert len(wheels) == len(sources) == 1
with zipfile.ZipFile(wheels[0]) as archive:
    names = archive.namelist()
    assert all(name.startswith("green/") or ".dist-info/" in name for name in names), (
        names
    )
    assert "green/commands/study.py" in names
    assert "green/docs_content/overview.md" in names
    assert "green/manual.py" in names
    assert "green/manual_content/manual.tex" in names
    assert "green/manual_content/02-setup.tex" in names
    assert "green/manual_content/housekeeper.json" in names
    assert "green/manual_content/references.tex" in names
    assert "green/manual_content/survey-desktop.png" in names
    assert "green/manual_content/survey-mobile.png" in names
    assert "green/manual_content/screenshots.json" in names
with tarfile.open(sources[0]) as archive:
    names = [name.split("/", 1)[-1] for name in archive.getnames()]
    assert not any(
        name.startswith(("green_jobs/", ".green/", "build/")) for name in names
    )
    assert "examples/gabor-granger/responses.csv" in names
    assert "scripts/smoke_installed.py" in names
    assert "scripts/capture_manual_preview.py" in names
    assert "green/manual_content/survey-desktop.png" in names
    assert "green/manual_content/manual.tex" in names
    assert "green/manual_content/02-setup.tex" in names
    assert "green/manual_content/housekeeper.json" in names
print("Distribution contents verified.")
