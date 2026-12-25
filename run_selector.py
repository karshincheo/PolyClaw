from __future__ import annotations

import argparse
import json
import logging
import sys
from datetime import datetime
from pathlib import Path

# Allow zero-install runs: the package lives under src/ (src-layout).
sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

from polyclaw.selector.explain import format_report
from polyclaw.selector.pipeline import LiveDataError, SelectionPipeline


def parse_as_of(value: str) -> datetime:
    try:
        return datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError as err:
        raise argparse.ArgumentTypeError(f"not an ISO 8601 timestamp: {value!r}") from err


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="PolyClaw: Polymarket bet selection framework (top 5 picks per category)."
    )
    parser.add_argument(
        "--input",
        type=str,
        default="data/sample_markets.json",
        help="Path to JSON markets payload (ignored when --live is set).",
    )
    parser.add_argument(
        "--live",
        action="store_true",
        help="Fetch live markets from Polymarket public APIs.",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=600,
        help="Maximum number of live markets to fetch when --live is set.",
    )
    parser.add_argument(
        "--output",
        type=str,
        default="data/selection_output.json",
        help="Path to write selection output JSON.",
    )
    parser.add_argument(
        "--external-signals",
        type=str,
        default=None,
        help="Path to external signals JSON used to estimate fair probabilities.",
    )
    parser.add_argument(
        "--require-external",
        action="store_true",
        help="Only allow markets that have matched external signals.",
    )
    parser.add_argument(
        "--enrich-urls",
        action=argparse.BooleanOptionalAction,
        default=None,
        help=(
            "Look up Polymarket event slugs over the network so market_url resolves. "
            "Default: on with --live, off when reading a file."
        ),
    )
    parser.add_argument(
        "--as-of",
        type=parse_as_of,
        default=None,
        metavar="ISO_TIME",
        help=(
            "Pin the clock (for example 2026-04-13T00:00:00Z) so a run is reproducible. "
            "Markets that ended at or before this time are skipped. Default: now."
        ),
    )
    display = parser.add_mutually_exclusive_group()
    display.add_argument(
        "--pretty",
        action="store_true",
        help="Print output JSON to stdout.",
    )
    display.add_argument(
        "--explain",
        action="store_true",
        help="Print a readable report that breaks each pick's edge into its drivers.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    # Warnings go to stderr so stdout stays clean JSON under --pretty.
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s: %(message)s", stream=sys.stderr)

    enrich = args.live if args.enrich_urls is None else args.enrich_urls
    pipeline = SelectionPipeline(
        external_signals_path=args.external_signals,
        require_external_signal=args.require_external,
        enrich_event_slugs=enrich,
        as_of=args.as_of,
    )
    if args.live:
        try:
            results = pipeline.run_with_public_api(limit=args.limit, enrich_event_slugs=enrich)
        except LiveDataError as err:
            print(f"error: {err}", file=sys.stderr)
            print("Run without --live to use the bundled sample data offline.", file=sys.stderr)
            return 1
        source = f"live Polymarket public API (limit {args.limit})"
    else:
        results = pipeline.run_from_file(args.input)
        source = args.input
    pipeline.write_output(args.output, results, as_of=args.as_of)

    if args.pretty:
        print(json.dumps(pipeline.to_output_dict(results, as_of=args.as_of), indent=2))
    elif args.explain:
        network = "market fetch" if args.live else "none"
        if enrich:
            network = f"{network} + event URL lookup" if args.live else "event URL lookup"
        print(format_report(results, source=source, counts=pipeline.last_run_counts, network=network))
        print(f"\nJSON written to {args.output}")
    else:
        total = sum(len(v) for v in results.values())
        per_cat = ", ".join(f"{cat}: {len(picks)}" for cat, picks in results.items())
        print(f"Selected {total} picks ({per_cat}) -> {args.output}")
        expired = pipeline.last_run_counts.get("expired", 0)
        if expired:
            print(f"Skipped {expired} markets whose end date has passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
