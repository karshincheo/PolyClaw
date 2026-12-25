"""Same input and same clock give byte-identical output, pinned by golden files."""

from __future__ import annotations

import ast
import json
import random
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

import run_selector
from polyclaw.selector.explain import DRIVER_LABELS, format_report, side_drivers
from polyclaw.selector.pipeline import SelectionPipeline

REPO_ROOT = Path(__file__).resolve().parent.parent
SAMPLE = REPO_ROOT / "data" / "sample_markets.json"
SIGNALS = REPO_ROOT / "tests" / "fixtures" / "external_signals.json"
AS_OF = "2026-04-13T00:00:00Z"
AS_OF_DT = datetime(2026, 4, 13, tzinfo=timezone.utc)

SAMPLE_ROWS: list[dict[str, Any]] = json.loads(SAMPLE.read_text(encoding="utf-8"))["markets"]
STDLIB_ONLY_FILES = (
    *sorted((REPO_ROOT / "src" / "polyclaw" / "selector").glob("*.py")),
    REPO_ROOT / "run_selector.py",
    REPO_ROOT / "scripts" / "no_network.py",
)


def timed_rows(hours_ahead: float = 30.0) -> list[dict[str, Any]]:
    """Sample markets with a resolution time, so the clock matters."""
    end = (AS_OF_DT + timedelta(hours=hours_ahead)).isoformat()
    return [{**row, "endDate": end} for row in SAMPLE_ROWS]


class TestGoldenOutput:
    """To refresh after an intended model change, rerun the command in each docstring."""

    def test_default_run_matches_committed_output(self, tmp_path: Path) -> None:
        """python run_selector.py --input data/sample_markets.json"""
        out = tmp_path / "out.json"
        assert run_selector.main(["--input", str(SAMPLE), "--output", str(out)]) == 0
        golden = REPO_ROOT / "data" / "selection_output.json"
        assert out.read_text(encoding="utf-8") == golden.read_text(encoding="utf-8")

    def test_external_signal_run_matches_golden(self, tmp_path: Path) -> None:
        """python run_selector.py --input data/sample_markets.json \
        --external-signals tests/fixtures/external_signals.json \
        --as-of 2026-04-13T00:00:00Z --output tests/golden/sample_with_signals.json"""
        out = tmp_path / "out.json"
        args = ["--input", str(SAMPLE), "--external-signals", str(SIGNALS), "--as-of", AS_OF, "--output", str(out)]
        assert run_selector.main(args) == 0
        golden = REPO_ROOT / "tests" / "golden" / "sample_with_signals.json"
        assert out.read_text(encoding="utf-8") == golden.read_text(encoding="utf-8")

    def test_golden_covers_both_sides_of_the_external_path(self) -> None:
        golden = json.loads((REPO_ROOT / "tests" / "golden" / "sample_with_signals.json").read_text(encoding="utf-8"))
        with_signal = [p for picks in golden.values() for p in picks if p["external_sources"]]
        assert {p["side"] for p in with_signal} == {"YES", "NO"}


class TestStableOrdering:
    def test_input_order_does_not_change_output(self) -> None:
        pipeline = SelectionPipeline(external_signals_path=SIGNALS, as_of=AS_OF_DT)
        expected = pipeline.to_output_dict(pipeline.run(SAMPLE_ROWS), as_of=AS_OF_DT)
        for seed in range(5):
            shuffled = list(SAMPLE_ROWS)
            random.Random(seed).shuffle(shuffled)
            assert pipeline.to_output_dict(pipeline.run(shuffled), as_of=AS_OF_DT) == expected

    def test_equal_scores_break_ties_on_market_id(self) -> None:
        twin_a = {**SAMPLE_ROWS[0], "id": "twin-a", "event": "twin-event-a", "question": "Will alpha beat omega?"}
        twin_b = {**SAMPLE_ROWS[0], "id": "twin-b", "event": "twin-event-b", "question": "Will delta beat sigma?"}
        for rows in ([twin_a, twin_b], [twin_b, twin_a]):
            picks = SelectionPipeline().run(rows)["NBA"]
            assert picks[0].score == picks[1].score
            assert [p.market.market_id for p in picks] == ["twin-a", "twin-b"]


class TestPinnedClock:
    def test_same_as_of_gives_same_output_whenever_it_runs(self) -> None:
        rows = timed_rows()
        runs = []
        for _ in range(2):
            pipeline = SelectionPipeline(external_signals_path=SIGNALS, as_of=AS_OF_DT)
            runs.append(pipeline.to_output_dict(pipeline.run(rows), as_of=AS_OF_DT))
        assert runs[0] == runs[1]
        hours = {p["hours_to_resolution"] for picks in runs[0].values() for p in picks}
        assert hours == {30.0}

    def test_as_of_drives_time_dependent_features(self) -> None:
        rows = timed_rows(hours_ahead=30.0)
        near = SelectionPipeline(as_of=AS_OF_DT).scorer.score
        far = SelectionPipeline(as_of=AS_OF_DT - timedelta(days=60)).scorer.score
        market = SelectionPipeline().client.normalize_markets(rows)[0]
        assert near(market).features.time_decay > far(market).features.time_decay
        assert near(market).p_model_yes != far(market).p_model_yes

    def test_naive_as_of_is_read_as_utc(self) -> None:
        rows = timed_rows()
        aware = SelectionPipeline(as_of=AS_OF_DT)
        naive = SelectionPipeline(as_of=AS_OF_DT.replace(tzinfo=None))
        assert aware.to_output_dict(aware.run(rows), as_of=aware.as_of) == naive.to_output_dict(
            naive.run(rows), as_of=naive.as_of
        )

    def test_cli_rejects_a_bad_as_of(self, capsys: pytest.CaptureFixture[str]) -> None:
        with pytest.raises(SystemExit) as exit_info:
            run_selector.main(["--as-of", "yesterday"])
        assert exit_info.value.code == 2
        assert "not an ISO 8601 timestamp" in capsys.readouterr().err


class TestEdgeDrivers:
    """The explanation must be the model's own arithmetic, not a story told after the fact."""

    @staticmethod
    def scored(rows: list[dict[str, Any]], **kwargs: Any) -> list[Any]:
        pipeline = SelectionPipeline(as_of=AS_OF_DT, **kwargs)
        return [pipeline.scorer.score(m) for m in pipeline.client.normalize_markets(rows)]

    @pytest.mark.parametrize("signals", [None, SIGNALS], ids=["heuristic", "external"])
    def test_drivers_sum_to_the_edge(self, signals: Path | None) -> None:
        for item in self.scored(timed_rows(), external_signals_path=signals):
            assert sum(item.edge_drivers.values()) == pytest.approx(item.edge_yes, abs=1e-9)
            assert set(item.edge_drivers) <= set(DRIVER_LABELS)

    @pytest.mark.parametrize("signals", [None, SIGNALS], ids=["heuristic", "external"])
    def test_no_unexplained_residual_when_no_guardrail_fires(self, signals: Path | None) -> None:
        # Sample prices sit well inside (0.02, 0.98), so no clamp or cap applies.
        # A "guardrail" term here would mean the drivers drifted from the model.
        for item in self.scored(timed_rows(), external_signals_path=signals):
            assert "guardrail" not in item.edge_drivers

    def test_external_path_reports_the_signal_as_a_driver(self) -> None:
        by_id = {s.market.market_id: s for s in self.scored(SAMPLE_ROWS, external_signals_path=SIGNALS)}
        assert "external_signal" in by_id["nba-1"].edge_drivers
        assert "external_signal" not in by_id["nba-2"].edge_drivers

    def test_longshot_guardrail_is_reported_not_hidden(self) -> None:
        longshot = {
            **SAMPLE_ROWS[0],
            "id": "longshot",
            "lastPriceYes": 0.01,
            "priceHistoryYes": [0.001, 0.002, 0.004, 0.006, 0.01],
            "orderbook": {"bestBidYes": 0.005, "bestAskYes": 0.015, "depthYes": 900000, "depthNo": 1000},
        }
        (item,) = self.scored([longshot])
        assert item.edge_drivers["guardrail"] < 0
        assert sum(item.edge_drivers.values()) == pytest.approx(item.edge_yes, abs=1e-9)

    def test_side_drivers_sum_to_the_selected_edge(self) -> None:
        for item in self.scored(SAMPLE_ROWS, external_signals_path=SIGNALS):
            assert sum(v for _, v in side_drivers(item)) == pytest.approx(item.selected_edge, abs=1e-9)

    def test_report_is_deterministic_and_states_its_limits(self) -> None:
        pipeline = SelectionPipeline()
        results = pipeline.run_from_file(SAMPLE)
        report = format_report(results, source="sample", counts=pipeline.last_run_counts)
        assert report == format_report(results, source="sample", counts=pipeline.last_run_counts)
        assert "Markets: 30 read, 0 past end date, 30 eligible, 25 selected" in report
        assert "Network calls: none" in report
        assert "has not been" in report and "validated against resolved markets" in report
        assert "coverage fill" in report


class TestStdlibOnly:
    """The README says the selector needs the standard library only. Keep it true."""

    @pytest.mark.parametrize("path", STDLIB_ONLY_FILES, ids=lambda p: p.name)
    def test_imports_are_stdlib_or_local(self, path: Path) -> None:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        modules: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                modules.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                modules.add(node.module)
        # Absolute imports may reach the selector package itself, nothing else in polyclaw.
        outside = {
            name
            for name in modules
            if name.split(".")[0] not in sys.stdlib_module_names and not name.startswith("polyclaw.selector")
        }
        assert outside == set()
