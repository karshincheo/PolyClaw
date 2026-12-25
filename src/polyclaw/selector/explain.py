"""Plain-text report that shows where each pick's edge comes from."""

from __future__ import annotations

from .models import ScoredMarket

DRIVER_LABELS = {
    "momentum_7d": "price trend",
    "momentum_1d": "latest price move",
    "order_imbalance": "order book imbalance",
    "volume_acceleration": "volume pickup",
    "volatility": "volatility penalty",
    "time_to_resolution": "time to resolution",
    "category_rule": "category keyword rule",
    "external_signal": "external signal",
    "microstructure_tilt": "microstructure tilt",
    "guardrail": "guardrail clamp",
}

_FILL_NOTES = {
    "coverage-fill": "coverage fill, did not pass the edge and quality rules",
    "relaxed-fill": "relaxed fill, passed the looser quality rules only",
}


def selection_tier(pick: ScoredMarket) -> str:
    """Which selection pass admitted this pick."""
    for tag, note in _FILL_NOTES.items():
        if tag in pick.rationale_tags:
            return note
    return "strict, passed every edge, liquidity and spread rule"


def side_drivers(pick: ScoredMarket) -> list[tuple[str, float]]:
    """Edge drivers signed toward the selected side, largest first.

    Values are in probability units and sum to ``pick.selected_edge``.
    """
    sign = 1.0 if pick.selected_side == "YES" else -1.0
    signed = [(name, sign * value) for name, value in pick.edge_drivers.items()]
    return sorted(signed, key=lambda item: (-abs(item[1]), item[0]))


def format_pick(index: int, pick: ScoredMarket) -> list[str]:
    is_yes = pick.selected_side == "YES"
    p_market = pick.p_market_yes if is_yes else 1.0 - pick.p_market_yes
    p_model = pick.p_model_yes if is_yes else 1.0 - pick.p_model_yes
    drivers = ", ".join(
        f"{DRIVER_LABELS.get(name, name)} {100 * value:+.1f}" for name, value in side_drivers(pick)
    )
    return [
        f"{index:>2}. {pick.selected_side:<3} {pick.market.question}",
        (
            f"    market {100 * p_market:.1f}%  model {100 * p_model:.1f}%  "
            f"edge {100 * pick.selected_edge:+.1f} pts  "
            f"EV {pick.expected_value:+.3f} per $1 share  confidence {pick.confidence:.2f}"
        ),
        f"    edge drivers (pts): {drivers or 'none'}",
        f"    tier: {selection_tier(pick)}",
    ]


def format_report(
    results: dict[str, list[ScoredMarket]],
    *,
    source: str,
    counts: dict[str, int] | None = None,
    network: str = "none",
) -> str:
    """Render picks as text, with the edge of each pick broken into its drivers."""
    counts = counts or {}
    lines = [
        "PolyClaw selector report",
        f"Source: {source}",
        (
            f"Markets: {counts.get('input', 0)} read, {counts.get('expired', 0)} past end date, "
            f"{counts.get('eligible', 0)} eligible, {counts.get('selected', 0)} selected"
        ),
        f"Network calls: {network}",
        "",
        "How to read this",
        "  market = price-implied probability of the picked side.",
        "  model  = this model's probability for the picked side.",
        "  edge   = model minus market, in percentage points.",
        "  EV     = expected profit per $1 payout share bought at the current ask.",
        "  edge drivers add up to the edge. Each one is a hand-set weight times a feature.",
        "",
        "Caveat: the model is a heuristic with hand-set weights. It has not been",
        "validated against resolved markets. Nothing here is a trade or a profit claim.",
    ]
    for category, picks in results.items():
        lines += ["", f"== {category} ({len(picks)} picks) =="]
        if not picks:
            lines.append("    no picks")
        for index, pick in enumerate(picks, start=1):
            lines += format_pick(index, pick)
    return "\n".join(lines)
