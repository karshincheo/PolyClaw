"""The selector makes no network calls unless asked, and survives a dead network."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import urlopen

import pytest

import run_selector
from polyclaw.selector.pipeline import LiveDataError, SelectionPipeline
from polyclaw.selector.polymarket_client import PolymarketPublicClient

REPO_ROOT = Path(__file__).resolve().parent.parent
SAMPLE = REPO_ROOT / "data" / "sample_markets.json"
SAMPLE_ROWS: list[dict[str, Any]] = json.loads(SAMPLE.read_text(encoding="utf-8"))["markets"]

NETWORK_FAILURES = [
    URLError("name resolution failed"),
    HTTPError("https://gamma-api.polymarket.com/events", 406, "Not Acceptable", None, None),  # type: ignore[arg-type]
    TimeoutError("timed out"),
    ConnectionResetError("connection reset by peer"),
    json.JSONDecodeError("Expecting value", "<html>", 0),
]


class FakeApi:
    """Stands in for ``PolymarketPublicClient._get_json`` and records every URL."""

    def __init__(self, *, markets: list[dict[str, Any]] | None = None, fail_events: Exception | None = None,
                 fail_markets: Exception | None = None, slugs: dict[str, str] | None = None):
        self.urls: list[str] = []
        self.markets = markets or []
        self.fail_events = fail_events
        self.fail_markets = fail_markets
        self.slugs = slugs or {}

    def __call__(self, url: str, *, timeout: int = 15) -> Any:
        self.urls.append(url)
        if "/events?" in url:
            if self.fail_events is not None:
                raise self.fail_events
            return [{"slug": slug, "markets": [{"id": market_id}]} for market_id, slug in self.slugs.items()]
        if "/markets?" in url:
            if self.fail_markets is not None:
                raise self.fail_markets
            # First page of the broad feed only; the cricket tag feed is empty.
            return self.markets if "tag_id" not in url and "offset=0" in url else []
        raise AssertionError(f"unexpected URL {url}")

    def install(self, monkeypatch: pytest.MonkeyPatch) -> FakeApi:
        monkeypatch.setattr(PolymarketPublicClient, "_get_json", lambda _client, url, **kw: self(url, **kw))
        return self


def flat(results: dict[str, list[Any]]) -> list[tuple[str, str, float]]:
    return [(p.market.market_id, p.selected_side, p.score) for picks in results.values() for p in picks]


class TestGuard:
    def test_guard_blocks_real_requests(self, network_blocked_error: type[Exception]) -> None:
        with pytest.raises(network_blocked_error):
            urlopen("https://gamma-api.polymarket.com/markets?limit=1", timeout=2)

    def test_guard_is_not_swallowed_by_graceful_degradation(self, network_blocked_error: type[Exception]) -> None:
        # Enrichment handles real network errors. The guard must still surface.
        with pytest.raises(network_blocked_error):
            SelectionPipeline(enrich_event_slugs=True).run_from_file(SAMPLE)


class TestOfflineByDefault:
    def test_run_from_file_never_calls_the_api(self, monkeypatch: pytest.MonkeyPatch) -> None:
        api = FakeApi().install(monkeypatch)
        results = SelectionPipeline().run_from_file(SAMPLE)
        assert api.urls == []
        assert sum(len(picks) for picks in results.values()) > 0

    def test_run_never_calls_the_api(self, monkeypatch: pytest.MonkeyPatch) -> None:
        api = FakeApi().install(monkeypatch)
        SelectionPipeline().run(SAMPLE_ROWS)
        assert api.urls == []

    def test_cli_file_mode_never_calls_the_api(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
        api = FakeApi().install(monkeypatch)
        out = tmp_path / "out.json"
        assert run_selector.main(["--input", str(SAMPLE), "--output", str(out)]) == 0
        assert api.urls == []
        assert json.loads(out.read_text(encoding="utf-8"))

    def test_cli_runs_with_no_network_and_no_site_packages(self, tmp_path: Path) -> None:
        """End to end in a fresh interpreter: sockets blocked, third-party packages hidden."""
        out = tmp_path / "out.json"
        proc = subprocess.run(
            [sys.executable, "-S", "scripts/no_network.py", "run_selector.py",
             "--input", "data/sample_markets.json", "--output", str(out)],
            cwd=REPO_ROOT, capture_output=True, text=True, timeout=60, check=False,
        )
        assert proc.returncode == 0, proc.stderr
        assert proc.stdout.startswith("Selected 25 picks")
        assert proc.stderr == ""

    def test_no_network_wrapper_really_blocks(self, tmp_path: Path) -> None:
        """Control for the test above: the same wrapper must stop a live run."""
        proc = subprocess.run(
            [sys.executable, "-S", "scripts/no_network.py", "run_selector.py",
             "--live", "--limit", "5", "--output", str(tmp_path / "out.json")],
            cwd=REPO_ROOT, capture_output=True, text=True, timeout=60, check=False,
        )
        assert proc.returncode != 0
        assert "NetworkBlockedError" in proc.stderr


class TestEnrichmentIsExplicit:
    def test_enrichment_sets_market_url(self, monkeypatch: pytest.MonkeyPatch) -> None:
        api = FakeApi(slugs={"nba-4": "knicks-76ers-game-1"}).install(monkeypatch)
        pipeline = SelectionPipeline(enrich_event_slugs=True)
        output = pipeline.to_output_dict(pipeline.run_from_file(SAMPLE))
        urls = {p["market_id"]: p["market_url"] for picks in output.values() for p in picks}
        assert urls["nba-4"] == "https://polymarket.com/event/knicks-76ers-game-1"
        assert len(api.urls) == 1 and "/events?" in api.urls[0]
        assert pipeline.warnings == []

    def test_cli_flag_turns_enrichment_on(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
        api = FakeApi(slugs={"nba-4": "knicks-76ers-game-1"}).install(monkeypatch)
        out = tmp_path / "out.json"
        assert run_selector.main(["--input", str(SAMPLE), "--output", str(out), "--enrich-urls"]) == 0
        assert len(api.urls) == 1
        picks = json.loads(out.read_text(encoding="utf-8"))["NBA"]
        assert picks[0]["market_url"] == "https://polymarket.com/event/knicks-76ers-game-1"


class TestGracefulDegradation:
    @pytest.mark.parametrize("failure", NETWORK_FAILURES, ids=lambda e: type(e).__name__)
    def test_failed_enrichment_keeps_picks_and_warns(
        self, failure: Exception, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        offline = SelectionPipeline().run_from_file(SAMPLE)
        FakeApi(fail_events=failure).install(monkeypatch)
        pipeline = SelectionPipeline(enrich_event_slugs=True)
        with caplog.at_level("WARNING"):
            degraded = pipeline.run_from_file(SAMPLE)

        assert flat(degraded) == flat(offline)
        assert len(pipeline.warnings) == 1
        assert "event URL lookup skipped" in pipeline.warnings[0]
        assert type(failure).__name__ in pipeline.warnings[0]
        assert [r.levelname for r in caplog.records] == ["WARNING"]

    def test_cli_keeps_stdout_as_clean_json_when_enrichment_fails(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str],
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """The dashboard parses --pretty stdout, so warnings must not land there."""
        FakeApi(fail_events=URLError("unreachable")).install(monkeypatch)
        with caplog.at_level("WARNING"):
            code = run_selector.main(
                ["--input", str(SAMPLE), "--output", str(tmp_path / "out.json"), "--enrich-urls", "--pretty"]
            )
        assert code == 0
        assert set(json.loads(capsys.readouterr().out)) == {"NBA", "Soccer", "Cricket", "Mentions", "Elections"}
        assert "event URL lookup skipped" in caplog.text


class TestLivePath:
    def test_live_run_fetches_scores_and_enriches(self, monkeypatch: pytest.MonkeyPatch) -> None:
        api = FakeApi(markets=SAMPLE_ROWS, slugs={"nba-4": "knicks-76ers-game-1"}).install(monkeypatch)
        pipeline = SelectionPipeline()
        results = pipeline.run_with_public_api(limit=100)

        assert flat(results) == flat(SelectionPipeline().run_from_file(SAMPLE))
        assert any("/markets?" in url for url in api.urls)
        assert any("/events?" in url for url in api.urls)
        assert pipeline.to_output_dict(results)["NBA"][0]["market_url"].endswith("/knicks-76ers-game-1")
        assert pipeline.warnings == []

    def test_live_run_can_skip_enrichment(self, monkeypatch: pytest.MonkeyPatch) -> None:
        api = FakeApi(markets=SAMPLE_ROWS).install(monkeypatch)
        SelectionPipeline().run_with_public_api(limit=100, enrich_event_slugs=False)
        assert api.urls and all("/events?" not in url for url in api.urls)

    def test_live_run_survives_event_lookup_failure_and_warns_once(self, monkeypatch: pytest.MonkeyPatch) -> None:
        api = FakeApi(markets=SAMPLE_ROWS, fail_events=NETWORK_FAILURES[1]).install(monkeypatch)
        pipeline = SelectionPipeline()
        results = pipeline.run_with_public_api(limit=100)

        assert flat(results) == flat(SelectionPipeline().run_from_file(SAMPLE))
        assert len(pipeline.warnings) == 1
        assert sum("/events?" in url for url in api.urls) == 1

    def test_live_run_without_markets_raises_a_clear_error(self, monkeypatch: pytest.MonkeyPatch) -> None:
        FakeApi(fail_markets=URLError("unreachable")).install(monkeypatch)
        with pytest.raises(LiveDataError, match="could not fetch live markets"):
            SelectionPipeline().run_with_public_api(limit=100)

    def test_cli_live_failure_exits_1_without_traceback(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        FakeApi(fail_markets=URLError("unreachable")).install(monkeypatch)
        out = tmp_path / "out.json"
        assert run_selector.main(["--live", "--output", str(out)]) == 1
        captured = capsys.readouterr()
        assert captured.out == ""
        assert captured.err.startswith("error: could not fetch live markets")
        assert "Traceback" not in captured.err
        assert not out.exists()
