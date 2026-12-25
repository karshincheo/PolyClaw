"""The ranking score treats a NO pick the same as its mirrored YES pick."""

from __future__ import annotations

import pytest

from polyclaw.selector.config import FrameworkConfig
from polyclaw.selector.models import MarketSnapshot, OrderBookSnapshot, ScoredMarket
from polyclaw.selector.scoring import MarketScorer

# A two point history keeps volatility at zero, and 24 hour volume equal to one
# seventh of 7 day volume keeps volume pickup at zero. Both terms push one way
# only (see "Known limits" in the README), so they would break the mirror.
BID, ASK = 0.57, 0.59
HISTORY = [0.50, 0.58]
DEPTH_YES, DEPTH_NO = 9000.0, 3000.0


def snapshot(market_id: str, *, mirrored: bool) -> MarketSnapshot:
    """One market, or the same market with YES and NO swapped."""
    if mirrored:
        book = OrderBookSnapshot(
            bid_yes=1.0 - ASK, ask_yes=1.0 - BID, bid_no=BID, ask_no=ASK, depth_yes=DEPTH_NO, depth_no=DEPTH_YES
        )
        history = [1.0 - p for p in HISTORY]
    else:
        book = OrderBookSnapshot(
            bid_yes=BID, ask_yes=ASK, bid_no=1.0 - ASK, ask_no=1.0 - BID, depth_yes=DEPTH_YES, depth_no=DEPTH_NO
        )
        history = list(HISTORY)
    return MarketSnapshot(
        market_id=market_id,
        question="Will the home side win?",
        category="NBA",
        event_group=market_id,
        end_time=None,
        volume_24h=1000.0,
        volume_7d=7000.0,
        liquidity=50000.0,
        last_price_yes=history[-1],
        price_history_yes=history,
        order_book=book,
    )


@pytest.fixture()
def pair() -> tuple[ScoredMarket, ScoredMarket]:
    scorer = MarketScorer(FrameworkConfig())
    return scorer.score(snapshot("rising", mirrored=False)), scorer.score(snapshot("falling", mirrored=True))


def test_pair_is_a_yes_pick_and_its_mirrored_no_pick(pair: tuple[ScoredMarket, ScoredMarket]) -> None:
    yes_pick, no_pick = pair
    assert (yes_pick.selected_side, no_pick.selected_side) == ("YES", "NO")
    assert yes_pick.features.momentum_7d == pytest.approx(0.08)
    assert no_pick.features.momentum_7d == pytest.approx(-0.08)
    assert no_pick.p_model_yes == pytest.approx(1.0 - yes_pick.p_model_yes)
    assert no_pick.selected_edge == pytest.approx(yes_pick.selected_edge)
    assert no_pick.expected_value == pytest.approx(yes_pick.expected_value)
    assert no_pick.confidence == pytest.approx(yes_pick.confidence)


def test_mirrored_no_pick_gets_the_same_score(pair: tuple[ScoredMarket, ScoredMarket]) -> None:
    yes_pick, no_pick = pair
    assert yes_pick.selected_edge > 0
    assert no_pick.score == pytest.approx(yes_pick.score, abs=1e-12)


def test_falling_yes_price_adds_to_a_no_pick_score(pair: tuple[ScoredMarket, ScoredMarket]) -> None:
    """Rebuild the NO pick's score by hand, with the trend counted in its favour."""
    _, no_pick = pair
    config = FrameworkConfig()
    weights = config.base_weights
    f = no_pick.features
    support = -f.momentum_7d
    assert support == pytest.approx(0.08)
    expected = config.category_weight_multipliers.get("NBA", 1.0) * (
        weights.edge * (no_pick.selected_edge + 0.5)
        + weights.confidence * no_pick.confidence
        + weights.liquidity * f.liquidity_score
        + weights.execution * f.execution_score
        + weights.momentum * (0.5 + 0.5 * support)
    )
    assert no_pick.score == pytest.approx(expected, abs=1e-12)
