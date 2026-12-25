"""End dates: a missing one must not tilt the model, a past one must drop the market."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

import run_selector
from polyclaw.selector.explain import format_report
from polyclaw.selector.features import is_past_end
from polyclaw.selector.pipeline import SelectionPipeline
from polyclaw.selector.polymarket_client import PolymarketPublicClient

REPO_ROOT = Path(__file__).resolve().parent.parent
SAMPLE = REPO_ROOT / "data" / "sample_markets.json"
TIMED = REPO_ROOT / "tests" / "fixtures" / "timed_markets.json"
TIMED_GOLDEN = REPO_ROOT / "tests" / "golden" / "timed_markets.json"
AS_OF = "2026-04-13T00:00:00Z"
AS_OF_DT = datetime(2026, 4, 13, tzinfo=timezone.utc)

SAMPLE_ROWS: list[dict[str, Any]] = json.loads(SAMPLE.read_text(encoding="utf-8"))["markets"]
TIMED_ROWS: list[dict[str, Any]] = json.loads(TIMED.read_text(encoding="utf-8"))["markets"]

# A market that gives the heuristic nothing to work with: a price and a tight
# book, but no history, no depth, no 7 day volume and no end date.
BARE_MARKET: dict[str, Any] = {
    "id": "bare-1",
    "question": "Will the home team win?",
    "category": "NBA",
    "event": "bare-event",
    "liquidity": 400000,
    "lastPriceYes": 0.40,
    "orderbook": {"bestBidYes": 0.39, "bestAskYes": 0.41},
}


def at(hours: float) -> str:
    return (AS_OF_DT + timedelta(hours=hours)).isoformat()


def score(row: dict[str, Any], as_of: datetime = AS_OF_DT) -> Any:
    pipeline = SelectionPipeline(as_of=as_of)
    (market,) = pipeline.client.normalize_markets([row])
    return pipeline.scorer.score(market)


def picked_ids(results: dict[str, list[Any]]) -> set[str]:
    return {p.market.market_id for picks in results.values() for p in picks}


class TestMissingEndDateIsNeutral:
    def test_no_end_date_adds_no_time_term(self) -> None:
        for row in SAMPLE_ROWS:
            assert "endDate" not in row
            item = score(row)
            assert item.features.time_decay == 0.0
            assert "time_to_resolution" not in item.edge_drivers

    def test_market_with_no_signal_gets_no_edge_either_way(self) -> None:
        item = score(BARE_MARKET)
        assert item.edge_drivers == {}
        assert item.p_model_yes == item.p_market_yes
        assert item.edge_yes == 0.0 and item.edge_no == 0.0

    @pytest.mark.parametrize("price", [0.10, 0.40, 0.50, 0.60, 0.90])
    def test_no_tilt_at_any_price(self, price: float) -> None:
        row = {**BARE_MARKET, "lastPriceYes": price, "orderbook": {"bestBidYes": price - 0.01, "bestAskYes": price + 0.01}}
        item = score(row)
        assert item.p_model_yes == pytest.approx(price, abs=1e-12)

    def test_unknown_end_date_scores_like_a_distant_one(self) -> None:
        # Both mean "no sign that resolution is near", so they must agree.
        unknown = score(BARE_MARKET)
        distant = score({**BARE_MARKET, "endDate": at(24 * 365 * 5)})
        assert distant.p_model_yes == pytest.approx(unknown.p_model_yes, abs=1e-9)

    def test_known_near_end_date_still_adds_the_time_term(self) -> None:
        # The fix removes the default only. The term itself is unchanged.
        item = score({**BARE_MARKET, "endDate": at(24)})
        assert item.edge_drivers["time_to_resolution"] == pytest.approx(0.04 * 0.7165313105737893)

    def test_sample_picks_are_no_longer_pushed_by_a_time_term(self) -> None:
        results = SelectionPipeline().run_from_file(SAMPLE)
        report = format_report(results, source="sample")
        assert "time to resolution" not in report.split("== NBA")[1]


class TestExpiredMarketsAreExcluded:
    def test_is_past_end(self) -> None:
        assert is_past_end(AS_OF_DT - timedelta(seconds=1), AS_OF_DT)
        assert is_past_end(AS_OF_DT, AS_OF_DT)
        assert not is_past_end(AS_OF_DT + timedelta(seconds=1), AS_OF_DT)
        assert not is_past_end(None, AS_OF_DT)
        # A naive end time is read as UTC, the same as everywhere else.
        assert is_past_end(datetime(2026, 4, 12, 23, 0), AS_OF_DT)

    def test_market_past_its_end_date_is_never_picked(self) -> None:
        # Open and active according to the API, but it ended 6,700 hours ago.
        stale = {**SAMPLE_ROWS[0], "id": "stale", "event": "stale-event", "endDate": at(-6700),
                 "active": True, "closed": False}
        fresh = {**SAMPLE_ROWS[1], "id": "fresh", "event": "fresh-event", "endDate": at(48)}
        pipeline = SelectionPipeline(as_of=AS_OF_DT)
        results = pipeline.run([stale, fresh])
        assert picked_ids(results) == {"fresh"}
        assert pipeline.last_run_counts == {"input": 2, "expired": 1, "eligible": 1, "selected": 1}

    def test_no_pick_has_negative_hours_to_resolution(self) -> None:
        pipeline = SelectionPipeline(as_of=AS_OF_DT)
        output = pipeline.to_output_dict(pipeline.run(TIMED_ROWS), as_of=AS_OF_DT)
        hours = [p["hours_to_resolution"] for picks in output.values() for p in picks]
        assert hours and all(h is None or h > 0 for h in hours)

    def test_market_without_an_end_date_is_kept(self) -> None:
        pipeline = SelectionPipeline(as_of=AS_OF_DT)
        results = pipeline.run([BARE_MARKET])
        assert pipeline.last_run_counts["expired"] == 0
        assert pipeline.last_run_counts["eligible"] == 1
        assert picked_ids(results) == {"bare-1"}

    def test_the_run_clock_decides_what_is_expired(self) -> None:
        row = {**SAMPLE_ROWS[0], "endDate": at(10)}
        before = SelectionPipeline(as_of=AS_OF_DT)
        after = SelectionPipeline(as_of=AS_OF_DT + timedelta(hours=11))
        assert picked_ids(before.run([row])) == {"nba-1"}
        assert picked_ids(after.run([row])) == set()
        assert (before.last_run_counts["expired"], after.last_run_counts["expired"]) == (0, 1)

    def test_closed_markets_are_not_counted_as_expired(self) -> None:
        closed = {**SAMPLE_ROWS[0], "endDate": at(-5), "closed": True}
        pipeline = SelectionPipeline(as_of=AS_OF_DT)
        pipeline.run([closed])
        assert pipeline.last_run_counts == {"input": 1, "expired": 0, "eligible": 0, "selected": 0}

    def test_live_run_drops_expired_markets(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def fake_get_json(_client: PolymarketPublicClient, url: str, **_kwargs: Any) -> Any:
            return TIMED_ROWS if "/markets?" in url and "tag_id" not in url and "offset=0" in url else []

        monkeypatch.setattr(PolymarketPublicClient, "_get_json", fake_get_json)
        pipeline = SelectionPipeline(as_of=AS_OF_DT)
        results = pipeline.run_with_public_api(limit=100, enrich_event_slugs=False)
        assert pipeline.last_run_counts["expired"] == 4
        assert picked_ids(results).isdisjoint({"nba-4", "nba-5", "soc-4", "soc-5"})


class TestSampleDoesNotDependOnTheClock:
    """The bundled sample has no end dates, so no clock can expire it."""

    def test_sample_has_no_end_dates(self) -> None:
        markets = PolymarketPublicClient(SelectionPipeline().config).normalize_markets(SAMPLE_ROWS)
        assert all(m.end_time is None for m in markets)

    @pytest.mark.parametrize("year", [2000, 2026, 2100])
    def test_sample_output_is_the_same_at_any_clock(self, year: int) -> None:
        pinned = SelectionPipeline(as_of=datetime(year, 1, 1, tzinfo=timezone.utc))
        output = pinned.to_output_dict(pinned.run_from_file(SAMPLE), as_of=pinned.as_of)
        committed = json.loads((REPO_ROOT / "data" / "selection_output.json").read_text(encoding="utf-8"))
        assert output == committed
        assert pinned.last_run_counts == {"input": 30, "expired": 0, "eligible": 30, "selected": 25}


class TestTimedFixture:
    """Markets with end dates, scored at a pinned clock and held by a golden file."""

    ARGS = ("--input", str(TIMED), "--as-of", AS_OF)

    def test_timed_run_matches_golden(self, tmp_path: Path) -> None:
        """python run_selector.py --input tests/fixtures/timed_markets.json \
        --as-of 2026-04-13T00:00:00Z --output tests/golden/timed_markets.json"""
        out = tmp_path / "out.json"
        assert run_selector.main([*self.ARGS, "--output", str(out)]) == 0
        assert out.read_text(encoding="utf-8") == TIMED_GOLDEN.read_text(encoding="utf-8")

    def test_golden_holds_only_live_markets(self) -> None:
        golden = json.loads(TIMED_GOLDEN.read_text(encoding="utf-8"))
        picks = [p for category in golden.values() for p in category]
        assert {p["market_id"] for p in picks} == {
            "nba-1", "nba-2", "nba-3", "nba-6", "soc-1", "soc-2", "soc-3", "soc-6",
        }
        assert {p["hours_to_resolution"] for p in picks} == {20.0, 200.0, None, 2000.0}
        with_term = {p["market_id"] for p in picks if "time_to_resolution" in p["edge_drivers"]}
        assert with_term == {"nba-1", "nba-2", "soc-1", "soc-2"}

    def test_summary_line_reports_skipped_markets(self, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
        assert run_selector.main([*self.ARGS, "--output", str(tmp_path / "out.json")]) == 0
        lines = capsys.readouterr().out.splitlines()
        assert lines[0].startswith("Selected 8 picks (NBA: 4, Soccer: 4, Cricket: 0, Mentions: 0, Elections: 0)")
        assert lines[1] == "Skipped 4 markets whose end date has passed."

    def test_report_shows_the_expired_count(self, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
        assert run_selector.main([*self.ARGS, "--output", str(tmp_path / "out.json"), "--explain"]) == 0
        assert "Markets: 12 read, 4 past end date, 8 eligible, 8 selected" in capsys.readouterr().out

    def test_pretty_stdout_stays_clean_json(self, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
        assert run_selector.main([*self.ARGS, "--output", str(tmp_path / "out.json"), "--pretty"]) == 0
        assert set(json.loads(capsys.readouterr().out)) == {"NBA", "Soccer", "Cricket", "Mentions", "Elections"}

    def test_without_as_of_the_fixture_expires_with_real_time(self) -> None:
        # Why the bundled sample carries no end dates: with them, the default
        # run would lose markets as real time passes.
        pipeline = SelectionPipeline(as_of=datetime(2030, 1, 1, tzinfo=timezone.utc))
        pipeline.run(TIMED_ROWS)
        assert pipeline.last_run_counts["expired"] == 10
