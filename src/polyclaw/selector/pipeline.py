from __future__ import annotations

import json
import logging
from datetime import datetime
from pathlib import Path
from typing import Any

from .config import CATEGORIES, FrameworkConfig
from .external_signals import ExternalSignalEngine
from .features import hours_until, is_past_end
from .models import RawMarket, ScoredMarket
from .polymarket_client import NETWORK_ERRORS, PolymarketPublicClient
from .scoring import MarketScorer
from .selection import BetSelector

logger = logging.getLogger(__name__)


class LiveDataError(RuntimeError):
    """Live markets could not be fetched from the public Polymarket API."""


class SelectionPipeline:
    """Normalize, score and select markets.

    Network use is explicit:

    - ``run`` and ``run_from_file`` make no network calls unless
      ``enrich_event_slugs`` is turned on.
    - ``run_with_public_api`` is the live path. It fetches markets and, by
      default, looks up event slugs so pick URLs resolve.

    Event slug lookup is optional decoration. If it fails, the picks are still
    returned, a warning is logged and the message is kept in ``self.warnings``.

    ``as_of`` pins the clock used for time-to-resolution, signal recency and
    the end date check. Leave it unset to use the current time.

    A market whose end date is at or before the clock is dropped before
    scoring, whatever the API's open and active flags say. The number dropped
    is in ``last_run_counts["expired"]``. A market with no end date is kept.
    """

    def __init__(
        self,
        config: FrameworkConfig | None = None,
        *,
        external_signals_path: str | Path | None = None,
        require_external_signal: bool = False,
        enrich_event_slugs: bool = False,
        as_of: datetime | None = None,
    ):
        self.config = config or FrameworkConfig()
        self.as_of = as_of
        self.enrich_event_slugs = enrich_event_slugs
        self.warnings: list[str] = []
        self.last_run_counts: dict[str, int] = {}
        self.client = PolymarketPublicClient(self.config)
        self.external_engine = (
            ExternalSignalEngine.from_file(external_signals_path)
            if external_signals_path
            else ExternalSignalEngine([])
        )
        self.scorer = MarketScorer(self.config, external_engine=self.external_engine, as_of=as_of)
        self.selector = BetSelector(self.config, as_of=as_of)
        self.require_external_signal = require_external_signal

    def run_with_public_api(
        self,
        *,
        limit: int = 600,
        enrich_event_slugs: bool = True,
    ) -> dict[str, list[ScoredMarket]]:
        try:
            raw_markets = self.client.fetch_markets(limit=limit, closed=False)
        except NETWORK_ERRORS as err:
            raise LiveDataError(
                f"could not fetch live markets from {self.config.gamma_base_url}: {_describe(err)}"
            ) from err
        if enrich_event_slugs:
            try:
                self.client.attach_event_slugs(raw_markets, closed=False, scan_limit=max(4000, limit * 2))
            except NETWORK_ERRORS as err:
                self._warn_enrichment_failed(err)
                # The same endpoint just failed; do not ask it again below.
                enrich_event_slugs = False
        return self.run(raw_markets, enrich_event_slugs=enrich_event_slugs)

    def run(
        self,
        raw_markets: list[RawMarket],
        *,
        enrich_event_slugs: bool | None = None,
    ) -> dict[str, list[ScoredMarket]]:
        normalized = self.client.normalize_markets(raw_markets)
        tradable = [
            m
            for m in normalized
            if m.category in CATEGORIES and self._is_public_tradable_market(m.metadata)
        ]
        # The API can keep reporting a market as open long after its end date.
        # Judge the end date against the run clock and drop those markets.
        filtered = [m for m in tradable if not is_past_end(m.end_time, self.as_of)]
        scored = [self.scorer.score(m) for m in filtered]
        if self.require_external_signal:
            scored = [s for s in scored if s.external_probability_yes is not None]
        selected = self.selector.select(scored)
        if self.enrich_event_slugs if enrich_event_slugs is None else enrich_event_slugs:
            self._enrich_selected_event_slugs(selected)

        self.last_run_counts = {
            "input": len(raw_markets),
            "expired": len(tradable) - len(filtered),
            "eligible": len(filtered),
            "selected": sum(len(picks) for picks in selected.values()),
        }
        # Always return each target category with a list.
        return {category: selected.get(category, []) for category in CATEGORIES}

    def run_from_file(self, input_path: str | Path) -> dict[str, list[ScoredMarket]]:
        payload = json.loads(Path(input_path).read_text(encoding="utf-8"))
        rows = payload["markets"] if isinstance(payload, dict) and "markets" in payload else payload
        if not isinstance(rows, list):
            raise ValueError("Input JSON must be a list of market objects or an object with a 'markets' list.")
        return self.run(rows)

    @staticmethod
    def to_output_dict(
        results: dict[str, list[ScoredMarket]],
        *,
        as_of: datetime | None = None,
    ) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for category, picks in results.items():
            out[category] = [
                {
                    "market_id": p.market.market_id,
                    "question": p.market.question,
                    "market_url": SelectionPipeline._market_url(p.market.metadata),
                    "side": p.selected_side,
                    "score": round(p.score, 4),
                    "confidence": round(p.confidence, 4),
                    "p_model_yes": round(p.p_model_yes, 4),
                    "p_market_yes": round(p.p_market_yes, 4),
                    "p_external_yes": (round(p.external_probability_yes, 4) if p.external_probability_yes is not None else None),
                    "external_confidence": round(p.external_confidence, 4),
                    "external_sources": p.external_sources,
                    "selected_edge": round(p.selected_edge, 4),
                    "expected_value": round(p.expected_value, 4),
                    "liquidity_score": round(p.features.liquidity_score, 4),
                    "spread_bps": round(p.features.spread_bps, 2),
                    "hours_to_resolution": SelectionPipeline._hours_to_resolution(p.market.end_time, as_of),
                    "event_group": p.market.event_group,
                    "condition_id": p.market.metadata.get("conditionId"),
                    "rationale_tags": p.rationale_tags,
                    "kelly_fraction": round(p.kelly_fraction, 4),
                    "recommended_stake_pct": round(p.recommended_stake_pct, 4),
                    "recommended_stake_usd": round(p.recommended_stake_usd, 2),
                    "strategy_type": p.strategy_type,
                    "p_calibrated": round(p.p_calibrated, 4) if p.p_calibrated is not None else None,
                    "edge_drivers": {name: round(value, 4) for name, value in p.edge_drivers.items()},
                }
                for p in picks
            ]
        return out

    @staticmethod
    def write_output(
        path: str | Path,
        results: dict[str, list[ScoredMarket]],
        *,
        as_of: datetime | None = None,
    ) -> None:
        serialized = SelectionPipeline.to_output_dict(results, as_of=as_of)
        # Fixed newline so the bytes are the same on every platform.
        Path(path).write_text(json.dumps(serialized, indent=2) + "\n", encoding="utf-8", newline="\n")

    @staticmethod
    def _market_url(metadata: dict[str, Any]) -> str | None:
        event_slug = metadata.get("eventSlug")
        condition_id = metadata.get("conditionId")
        if event_slug:
            base = f"https://polymarket.com/event/{event_slug}"
            return f"{base}?tid={condition_id}" if condition_id else base
        slug = metadata.get("slug")
        if slug:
            return f"https://polymarket.com/event/{slug}"
        return None

    @staticmethod
    def _hours_to_resolution(end_time: datetime | None, as_of: datetime | None = None) -> float | None:
        hours = hours_until(end_time, as_of)
        return None if hours is None else round(hours, 2)

    def _enrich_selected_event_slugs(self, selected: dict[str, list[ScoredMarket]]) -> None:
        market_ids = {
            p.market.market_id
            for picks in selected.values()
            for p in picks
            if p.market.market_id
        }
        if not market_ids:
            return
        # Use a deep scan for selected picks to avoid dead URL fallbacks.
        try:
            lookup = self.client.fetch_event_slug_lookup(set(market_ids), closed=False, scan_limit=120000)
        except NETWORK_ERRORS as err:
            self._warn_enrichment_failed(err)
            return
        if not lookup:
            return
        for picks in selected.values():
            for item in picks:
                event_slug = lookup.get(item.market.market_id)
                if event_slug:
                    item.market.metadata["eventSlug"] = event_slug

    def _warn_enrichment_failed(self, err: Exception) -> None:
        message = (
            "event URL lookup skipped, the Polymarket API was not reachable "
            f"({_describe(err)}). Picks are unchanged, but market_url may be missing."
        )
        self.warnings.append(message)
        logger.warning(message)

    @staticmethod
    def _is_public_tradable_market(metadata: dict[str, Any]) -> bool:
        if not isinstance(metadata, dict):
            return False
        if metadata.get("closed") is True:
            return False
        if metadata.get("archived") is True:
            return False
        if metadata.get("active") is False:
            return False
        return metadata.get("acceptingOrders") is not False


def _describe(err: Exception) -> str:
    text = str(err).strip()
    return f"{type(err).__name__}: {text}" if text else type(err).__name__
