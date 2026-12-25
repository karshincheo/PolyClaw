"""Output pasted into the README must be what the code prints today."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

import run_selector

REPO_ROOT = Path(__file__).resolve().parent.parent
README = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
SAMPLE = "data/sample_markets.json"
TIMED = "tests/fixtures/timed_markets.json"


def fenced(language: str) -> list[str]:
    return re.findall(rf"```{language}\n(.*?)```", README, flags=re.DOTALL)


def stdout_of(args: list[str], tmp_path: Path, capsys: pytest.CaptureFixture[str], shown_output: str) -> str:
    """Run the CLI from the repo root and show the output path the README uses."""
    out = tmp_path / "out.json"
    assert run_selector.main([*args, "--output", str(out)]) == 0
    return capsys.readouterr().out.replace(str(out), shown_output)


@pytest.fixture(autouse=True)
def _run_from_repo_root(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(REPO_ROOT)


def test_explain_excerpts_are_real(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    report = stdout_of(["--input", SAMPLE, "--explain"], tmp_path, capsys, "data/selection_output.json")
    excerpts = [block for block in fenced("text") if "edge drivers (pts)" in block]
    assert len(excerpts) == 2
    assert report.startswith(excerpts[0])
    assert all(block in report for block in excerpts)


def test_summary_lines_are_real(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    sample = stdout_of(["--input", SAMPLE], tmp_path, capsys, "data/selection_output.json")
    timed = stdout_of(["--input", TIMED, "--as-of", "2026-04-13T00:00:00Z"], tmp_path, capsys, "/tmp/picks.json")
    blocks = fenced("text")
    assert sample in blocks
    assert timed in blocks
    assert any(sample in block and block.startswith("$ time") for block in blocks)


def test_output_shape_example_is_the_first_committed_pick() -> None:
    (example,) = [json.loads(block) for block in fenced("json") if '"edge_drivers"' in block]
    committed = json.loads((REPO_ROOT / "data" / "selection_output.json").read_text(encoding="utf-8"))
    assert example == {"NBA": [committed["NBA"][0]]}


def test_stated_sample_counts_are_real() -> None:
    committed = json.loads((REPO_ROOT / "data" / "selection_output.json").read_text(encoding="utf-8"))
    picks = [p for category in committed.values() for p in category]
    yes = sum(p["side"] == "YES" for p in picks)
    fills = sum("coverage-fill" in p["rationale_tags"] for p in picks)
    assert f"{yes} of {len(picks)} picks are YES" in README
    assert f"Five of the {len(picks)} sample picks only made it as fillers" in README and fills == 5
