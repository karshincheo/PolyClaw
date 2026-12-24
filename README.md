# PolyClaw

[![CI](https://github.com/karshincheo/PolyClaw/actions/workflows/ci.yml/badge.svg)](https://github.com/karshincheo/PolyClaw/actions/workflows/ci.yml) [![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

**Quant bet-selection engine for Polymarket.** It normalizes market data, builds microstructure features, blends external signals (odds, polls, forecasts) into a fair probability, and picks the highest scoring bets under risk and diversification rules. Every pick comes with a breakdown of where its edge comes from.

Covers five market categories: NBA, soccer, cricket, political mentions, and elections.

![PolyClaw dashboard showing live Polymarket picks with edge, model view, and market probability per market](docs/assets/dashboard.png)

*Dashboard showing picks from the selector on live market data. Paper trading only: no live keys, no positions.*

**Status, stated plainly.** This is a research project. The scoring model is a heuristic with hand-set weights. It has not been backtested against resolved markets, so its "edge" is a model opinion and not a measured result. The bundled sample markets are illustrative. Nothing here places real orders by default, and nothing here is a profit claim.

## Verify it yourself in 60 seconds

You need Python 3.10 or newer and git. Nothing to install, no API keys.

```bash
git clone https://github.com/karshincheo/PolyClaw.git && cd PolyClaw
python3 -S scripts/no_network.py run_selector.py --input data/sample_markets.json
git status --short data/
```

Output of the second command:

```text
Selected 25 picks (NBA: 5, Soccer: 5, Cricket: 5, Mentions: 5, Elections: 5) -> data/selection_output.json
```

The third command prints nothing. That one run checks three claims:

| Claim | How the run checks it |
| --- | --- |
| The selector needs the standard library only | `python3 -S` hides site-packages, so a third-party import would fail |
| A file run makes no network calls | `scripts/no_network.py` makes every socket call raise, so a network call would crash the run |
| Output is reproducible | The run rewrites `data/selection_output.json`. `git status` stays clean, so the bytes match the committed file |

`make verify` runs the same check. CI runs it on Python 3.10 and 3.12 in a job that installs nothing, and the test suite blocks sockets for every test (`tests/conftest.py`).

It is quick. On the machine that produced the output in this README:

```text
$ time python3 run_selector.py --input data/sample_markets.json
Selected 25 picks (NBA: 5, Soccer: 5, Cricket: 5, Mentions: 5, Elections: 5) -> data/selection_output.json

real	0m0.096s
user	0m0.080s
sys	0m0.016s
```

### See where the edge comes from

```bash
python3 run_selector.py --input data/sample_markets.json --explain    # or: make demo
```

First lines of the real output:

```text
PolyClaw selector report
Source: data/sample_markets.json
Markets: 30 read, 30 eligible, 25 selected
Network calls: none

How to read this
  market = price-implied probability of the picked side.
  model  = this model's probability for the picked side.
  edge   = model minus market, in percentage points.
  EV     = expected profit per $1 payout share bought at the current ask.
  edge drivers add up to the edge. Each one is a hand-set weight times a feature.

Caveat: the model is a heuristic with hand-set weights. It has not been
validated against resolved markets. Nothing here is a trade or a profit claim.

== NBA (5 picks) ==
 1. YES Will Knicks win Game 1 vs 76ers playoff series?
    market 48.0%  model 58.2%  edge +10.2 pts  EV +0.092 per $1 share  confidence 0.92
    edge drivers (pts): volume pickup +4.3, category keyword rule +2.5, time to resolution +2.0, price trend +1.1, order book imbalance +0.4, volatility penalty -0.2, latest price move +0.1
    tier: strict, passed every edge, liquidity and spread rule
 2. YES Will Celtics beat Heat on April 14?
    market 61.0%  model 68.9%  edge +7.9 pts  EV +0.069 per $1 share  confidence 0.92
    edge drivers (pts): volume pickup +3.5, time to resolution +2.0, price trend +1.4, order book imbalance +1.1, volatility penalty -0.2, latest price move +0.1
    tier: strict, passed every edge, liquidity and spread rule
```

The drivers of a pick always add up to its edge, and a test enforces that. The report also says which selection pass let a pick in. One sample pick only made it as a filler, and the report says so:

```text
 5. YES Will a federal court hearing mention Trump immunity this month?
    market 47.0%  model 48.2%  edge +1.2 pts  EV +0.002 per $1 share  confidence 0.90
    edge drivers (pts): volume pickup +2.6, category keyword rule -2.0, time to resolution +2.0, price trend -1.3, volatility penalty -0.2, order book imbalance +0.2, latest price move -0.1
    tier: coverage fill, did not pass the edge and quality rules
```

## How it works

```mermaid
flowchart LR
    PM[Polymarket APIs<br/>or a JSON file] --> N[Normalizer]
    N --> F[Feature engineering]
    EXT[External signals<br/>odds · polls · forecasts] --> C[Consensus probability engine]
    F --> S[Scoring<br/>edge · EV · confidence]
    C --> S
    S --> SEL[Risk-constrained<br/>top-N selector]
    SEL --> D[Flask + React dashboard]
```

1. Normalize Polymarket public-market JSON payloads into one schema.
2. Build features: spread, liquidity, order book imbalance, price trend, volume change, volatility, time to resolution.
3. Estimate a fair probability (`p_model`). With a matching external signal, blend it with the market price by signal confidence. Without one, apply the heuristic adjustments to the market price.
4. Compute edge and expected value for the YES and NO sides, and a fractional Kelly stake.
5. Apply quality and diversification rules in three passes: strict, relaxed, then coverage fill.
6. Return up to 5 picks per category.

In the dashboard, each pick can also get LLM commentary (OpenAI chat completions). Without an `OPENAI_API_KEY` the commentary is skipped.

## Network behaviour

| Command | Network use |
| --- | --- |
| `run_selector.py --input FILE` | None |
| `run_selector.py --input FILE --enrich-urls` | One optional lookup of Polymarket event slugs, so `market_url` resolves |
| `run_selector.py --live` | Fetches open markets, then looks up event slugs (`--no-enrich-urls` skips the lookup) |

The event slug lookup is decoration. If it fails, the run still finishes with the same picks and logs one warning to stderr:

```text
WARNING: event URL lookup skipped, the Polymarket API was not reachable (<error>). Picks are unchanged, but market_url may be missing.
```

If `--live` cannot fetch markets at all, the command prints a one line error and exits with status 1.

## Reproducible runs

Scores depend on the clock in two places: time to resolution and the age of external signals. `--as-of` pins the clock:

```bash
python3 run_selector.py --input data/sample_markets.json \
  --external-signals tests/fixtures/external_signals.json \
  --as-of 2026-04-13T00:00:00Z --output /tmp/picks.json
```

Same input and same `--as-of` give the same bytes. Picks are ordered by score, and ties break on market id, so the order of the input file does not matter. Two golden files pin this in the tests: `data/selection_output.json` and `tests/golden/sample_with_signals.json`. The bundled sample markets have no end dates, so the default sample run does not depend on the clock.

## Structure

Two subsystems share this repo.

**Selector** (`src/polyclaw/selector/`, standard library only):

- `config.py`: framework config, category list, risk constraints.
- `models.py`: internal dataclasses.
- `polymarket_client.py`: public-API assumptions and the normalization layer.
- `features.py`: feature engineering and the single clock (`resolve_now`).
- `external_signals.py`: external signal ingestion and the consensus probability engine.
- `scoring.py`: fair probability, EV, confidence, Kelly sizing, edge drivers.
- `selection.py`: constrained top-N selector.
- `explain.py`: the readable report behind `--explain`.
- `pipeline.py`: end-to-end orchestration.
- `run_selector.py` (repo root): CLI entry point. Runs with no install.

The selector imports nothing outside the standard library. A test parses its imports to keep that true, and `mypy --strict` passes on it.

**Platform** (`src/polyclaw/`, the installed package). This part has third-party dependencies (Flask, httpx, pydantic, py-clob-client) and needs `pip install -e .`:

- `clients/`: Gamma and CLOB API clients with normalization.
- `ingestion/`: scheduled market snapshot collection.
- `storage/`: persistence layer.
- `backtest/`: backtest engine and strategy implementations.
- `trading/`: paper and live execution.
- `web/`: Flask app serving the React dashboard (`polyclaw web`).
- `cli.py`: `polyclaw` console commands, including `fetch-markets`, `daemon`, `trade`, `portfolio`, `history`, `paper-reset`, `web`.

Configuration reference: every variable is documented in [.env.example](.env.example) (paper vs live mode, API endpoints, risk limits). Roadmap: [docs/POLYCLAW_V2_ROADMAP.md](docs/POLYCLAW_V2_ROADMAP.md) · Dashboard API contract: [frontend/docs/api-contract.md](frontend/docs/api-contract.md)

## Public API Assumptions

The client assumes a common documented split:
- Market metadata API (`gamma` style): `GET /markets`
- CLOB API (`execution` style): `GET /book`, `GET /trades`

Field names may differ by endpoint/version. The normalizer maps common aliases into one internal schema.

## Quick Start

```bash
python3 run_selector.py --input data/sample_markets.json --pretty
```

This prints the picks as JSON and writes them to `data/selection_output.json` (change the path with `--output`). Useful flags:

| Flag | What it does |
| --- | --- |
| `--explain` | Print the readable report instead of JSON |
| `--pretty` | Print the output JSON to stdout |
| `--as-of ISO_TIME` | Pin the clock for a reproducible run |
| `--external-signals FILE` | Blend external probabilities into the model |
| `--require-external` | Keep only markets that matched an external signal |
| `--live` | Fetch open markets from the public Polymarket API |
| `--enrich-urls`, `--no-enrich-urls` | Turn the event slug lookup on or off |

## Dashboard

The React dashboard source lives in `frontend/`. Pre-built assets are committed at
`src/polyclaw/web/static/app`, so Node is only needed if you change the frontend.

Install the package (provides the `polyclaw` command) and run the web server:

```bash
pip install -e .
polyclaw web --host 127.0.0.1 --port 8000
```

Then open `http://127.0.0.1:8000/` and log in with the demo credentials
`alex@polyclaw.local` / `demo1234`. The Opportunities tab shows live picks from
the selector service (it shells out to `run_selector.py --live`); the positions,
overview, and auth flows are prototype-grade with local seed data.

Rebuild the frontend only if you change `frontend/`:

```bash
cd frontend && npm install && npm run build
```

For frontend-only development:

```bash
cd frontend
npm run dev
```

### Live Polymarket Run

```bash
python3 run_selector.py --live --limit 1000 --output data/live_selection_output.json --pretty
```

This fetches live open markets from the configured public Polymarket endpoints and writes recommendations to `data/live_selection_output.json`. It needs network access.

Note: live fetch uses paginated `/markets` pulls and also supplements cricket with Polymarket's cricket tag feed, so IPL and other cricket markets are not missed due to broad-feed ordering.

### External Signal Driven Run

```bash
python3 run_selector.py \
  --live \
  --limit 1200 \
  --external-signals data/external_signals.sample.json \
  --output data/live_selection_output_external.json \
  --pretty
```

Use your own signal file in place of `data/external_signals.sample.json`.
Without an external signal match for a market, the scorer falls back to the heuristic fair value.
If you want external-only picks, add `--require-external`.

External signal file shape:

```json
{
  "signals": [
    {
      "category": "NBA",
      "source": "consensus-odds",
      "market_ref": "2026-nba-champion",
      "match_terms": ["cavaliers", "nba finals"],
      "probability_yes": 0.055,
      "confidence": 0.82,
      "weight": 1.2,
      "timestamp": "2026-04-12T14:30:00Z"
    }
  ]
}
```

## Output Shape

One real pick from `data/selection_output.json`:

```json
{
  "NBA": [
    {
      "market_id": "nba-4",
      "question": "Will Knicks win Game 1 vs 76ers playoff series?",
      "market_url": null,
      "side": "YES",
      "score": 0.7566,
      "confidence": 0.9172,
      "p_model_yes": 0.5822,
      "p_market_yes": 0.48,
      "p_external_yes": null,
      "external_confidence": 0.0,
      "external_sources": [],
      "selected_edge": 0.1022,
      "expected_value": 0.0922,
      "liquidity_score": 0.9787,
      "spread_bps": 200.0,
      "hours_to_resolution": null,
      "event_group": "knicks-76ers-g1",
      "condition_id": null,
      "rationale_tags": [
        "nba",
        "strong-edge",
        "high-confidence",
        "good-liquidity",
        "positive-ev"
      ],
      "kelly_fraction": 0.1809,
      "recommended_stake_pct": 0.0452,
      "recommended_stake_usd": 452.13,
      "strategy_type": "directional",
      "p_calibrated": 0.464,
      "edge_drivers": {
        "momentum_7d": 0.0112,
        "momentum_1d": 0.001,
        "order_imbalance": 0.0036,
        "volume_acceleration": 0.0431,
        "volatility": -0.0016,
        "time_to_resolution": 0.02,
        "category_rule": 0.025
      }
    }
  ]
}
```

`edge_drivers` splits `p_model_yes - p_market_yes` into its parts, in probability units. `recommended_stake_usd` assumes the default 10,000 paper bankroll in `config.py`.

## Development

```bash
pip install -e . pytest ruff mypy
make check      # ruff, mypy --strict on the selector, make verify, pytest
```

No test can reach the network: an autouse fixture in `tests/conftest.py` makes socket calls raise. Tests that need API data fake `PolymarketPublicClient._get_json`.

## Known limits

- The heuristic weights and the favorite-longshot calibration curve are hand-set. Neither is fitted to resolved markets.
- A market with no end date gets a neutral time term, which adds 2 points toward YES. You can see it as `time to resolution +2.0` in the report above.
- The coverage fill pass can add picks that failed the edge rules so that each category has 5. The report and the `coverage-fill` tag mark them.
- A live run keeps any market the API reports as open, even when its end date has passed. Check `hours_to_resolution` before trusting a live pick.
- Sample data covers 30 illustrative markets. It shows that the pipeline runs. It does not show that the model is right.

## Notes for Next Step (Strategy Planner)

This framework intentionally separates signal generation from execution sizing, so a later strategy planner can consume output and apply:
- stake sizing (Kelly/vol-targeted),
- inventory and risk budgets,
- execution tactics (limit laddering, slippage controls),
- portfolio-level hedging rules.
