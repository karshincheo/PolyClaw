"""End dates: a missing one must not tilt the model."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from polyclaw.selector.explain import format_report
from polyclaw.selector.pipeline import SelectionPipeline

REPO_ROOT = Path(__file__).resolve().parent.parent
SAMPLE = REPO_ROOT / "data" / "sample_markets.json"
AS_OF_DT = datetime(2026, 4, 13, tzinfo=timezone.utc)

SAMPLE_ROWS: list[dict[str, Any]] = json.loads(SAMPLE.read_text(encoding="utf-8"))["markets"]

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
