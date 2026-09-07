"""Installation diagnostics without executing another Green installation."""

import importlib.metadata
import importlib.util
from pathlib import Path
import shutil
import sys

from . import __version__


def installation_info() -> tuple[dict, list[dict]]:
    dependencies = {}
    for name in ("green", "numpy", "scipy", "typer", "pyarrow", "edsl"):
        try:
            dependencies[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            dependencies[name] = None
    executable = shutil.which("green")
    expected = Path(sys.executable).parent / "green"
    warnings = []
    if (
        executable
        and expected.exists()
        and Path(executable).resolve() != expected.resolve()
    ):
        warnings.append(
            {
                "code": "GREEN_PATH_MISMATCH",
                "message": "The Green on PATH differs from this Python environment's executable.",
                "path_executable": executable,
                "environment_executable": str(expected),
            }
        )
    if dependencies["green"] != __version__:
        warnings.append(
            {
                "code": "GREEN_VERSION_MISMATCH",
                "message": "Loaded source and installed distribution versions differ.",
            }
        )
    return {
        "version": __version__,
        "package_path": str(Path(__file__).resolve().parent),
        "python_executable": sys.executable,
        "path_executable": executable,
        "environment_executable": str(expected),
        "dependencies": dependencies,
        "capabilities": {
            "guide": True,
            "next": True,
            "study_spec": "1.0",
            "json_errors": True,
            "parquet": importlib.util.find_spec("pyarrow") is not None,
            "fielding": importlib.util.find_spec("edsl") is not None,
        },
    }, warnings
