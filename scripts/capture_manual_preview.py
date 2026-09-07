"""Capture real Runway previews; never publish a survey or execute an EP job.

Requires Runway, Playwright, and a local browser. Runway is an optional authoring
tool, not a dependency of Green or the normal offline manual build.
"""

from __future__ import annotations

import argparse
import hashlib
from importlib.metadata import distribution, version
import json
from pathlib import Path
import shutil
import subprocess
import sys


def digest(path):
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def input_hashes(path):
    if path.is_file():
        return {path.name: digest(path)}
    return {
        str(child.relative_to(path)): digest(child)
        for child in sorted(path.rglob("*"))
        if child.is_file() and ".git" not in child.relative_to(path).parts
    }


def capture(
    survey, schema, output, *, channel="chrome", question="choice_v1_t1", assets_dirs=()
):
    from playwright.sync_api import sync_playwright

    survey, schema, output = survey.resolve(), schema.resolve(), output.resolve()
    if not survey.exists() or not schema.is_file():
        raise ValueError(
            "Build survey.ep and humanize-schema.json with green field build first."
        )
    output.mkdir(parents=True, exist_ok=True)
    source_hashes = input_hashes(survey)
    check_argv = [
        sys.executable,
        "-m",
        "runway",
        "check",
        str(survey),
        "--schema",
        str(schema),
        "--json",
    ]
    checked = subprocess.run(check_argv, check=True, capture_output=True, text=True)
    check = json.loads(checked.stdout)
    questions = check["surveys"][0]["questions"]
    selected = next(item for item in questions if item["name"] == question)
    if selected["status"] != "drawn":
        raise ValueError("Selected question has no supported Runway control.")
    render_argv = [
        sys.executable,
        "-m",
        "runway",
        "render",
        str(survey),
        "--schema",
        str(schema),
        "-o",
        str(output),
    ]
    subprocess.run(render_argv, check=True, capture_output=True, text=True)
    html = output / (survey.stem + ".html")
    if source_hashes != input_hashes(survey):
        raise ValueError(
            "Runway changed the survey input; review any Coop-linked package before capturing."
        )
    captured = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel=channel or None, headless=True)
        try:
            browser_version = browser.version
            for name, width, height in (("desktop", 1440, 800), ("mobile", 430, 932)):
                context = browser.new_context(
                    viewport={"width": width, "height": height},
                    device_scale_factor=2,
                    locale="en-US",
                    timezone_id="UTC",
                    color_scheme="light",
                    is_mobile=name == "mobile",
                    has_touch=name == "mobile",
                )
                blocked = set()

                def route_request(route):
                    if route.request.url.startswith(("file:", "data:", "about:")):
                        route.continue_()
                    else:
                        blocked.add(route.request.url)
                        route.abort()

                context.route("**/*", route_request)
                page = context.new_page()
                page.goto(html.as_uri(), wait_until="networkidle")
                page.locator("#preview-question-select").select_option(
                    str(selected["position"] - 1)
                )
                panel = page.locator(".preview-panel.is-active")
                panel.wait_for(state="visible")
                if panel.get_attribute("data-question-name") != question:
                    raise ValueError(
                        "The active preview is not the requested question."
                    )
                page.evaluate("document.fonts.ready")
                table = panel.locator("table")
                table.wait_for(state="visible")
                # Real browser scrolling, not a restyled/reconstructed survey.
                table.evaluate("""el => {
                    el.scrollIntoView({block: 'start'});
                    for (let p = el.parentElement; p; p = p.parentElement) {
                        if (p.scrollTop > 0) { p.scrollTop = Math.max(0, p.scrollTop - 70); break; }
                    }
                }""")
                image_path = output / f"survey-{name}.png"
                page.screenshot(path=str(image_path), animations="disabled")
                captured.append(
                    {
                        "file": image_path.name,
                        "sha256": digest(image_path),
                        "viewport": {"width": width, "height": height},
                        "device_scale_factor": 2,
                        "question": question,
                        "scroll": "attribute table",
                        "blocked_requests": sorted(blocked),
                        "table_bounds": table.bounding_box(),
                        "visible_panel_text": panel.inner_text(),
                    }
                )
                context.close()
        finally:
            browser.close()
    direct_url = distribution("runway").read_text("direct_url.json")
    manifest = {
        "schema": "green-manual-screenshots-v1",
        "synthetic_study": True,
        "kind": "Runway static preview; not a hosted Humanize survey",
        "question": question,
        "runway_version": version("runway"),
        "runway_source": json.loads(direct_url) if direct_url else None,
        "playwright_version": version("playwright"),
        "browser_version": browser_version,
        "browser_channel": channel,
        "survey_hashes": source_hashes,
        "humanize_schema_hash": digest(schema),
        "html_hash": digest(html),
        "check": check,
        "commands": [check_argv, render_argv],
        "screenshots": captured,
        "network": "All browser network requests blocked; Google Fonts uses local fallback metrics.",
        "limitations": [
            "No response submission, validation, recruitment or skip/version-assignment test.",
            "The toolbar browses all authored tasks; this is not a deployed respondent flow.",
        ],
    }
    (output / "screenshots.json").write_text(json.dumps(manifest, indent=2) + "\n")
    for directory in assets_dirs:
        directory = directory.resolve()
        directory.mkdir(parents=True, exist_ok=True)
        if directory != output:
            for filename in (
                "survey-desktop.png",
                "survey-mobile.png",
                "screenshots.json",
            ):
                shutil.copyfile(output / filename, directory / filename)
    return {
        "html": str(html),
        "manifest": str(output / "screenshots.json"),
        "screenshots": [str(output / item["file"]) for item in captured],
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--survey", type=Path, required=True)
    parser.add_argument("--schema", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument(
        "--channel",
        default="chrome",
        help="Playwright browser channel; empty uses bundled Chromium.",
    )
    parser.add_argument("--question", default="choice_v1_t1")
    parser.add_argument(
        "--assets-dir",
        type=Path,
        action="append",
        default=[],
        help="Copy captured PNGs and their manifest into this directory; repeat as needed. Overwrites these three files only.",
    )
    args = parser.parse_args()
    print(
        json.dumps(
            capture(
                args.survey,
                args.schema,
                args.output_dir,
                channel=args.channel,
                question=args.question,
                assets_dirs=args.assets_dir,
            )
        )
    )
