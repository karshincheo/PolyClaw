"""Keyword rules match whole words and whole phrases, never substrings."""

from __future__ import annotations

import pytest

from polyclaw.selector.config import FrameworkConfig
from polyclaw.selector.external_signals import ExternalSignal, ExternalSignalEngine
from polyclaw.selector.features import build_feature_vector
from polyclaw.selector.models import MarketSnapshot
from polyclaw.selector.polymarket_client import PolymarketPublicClient
from polyclaw.selector.scoring import MarketScorer
from polyclaw.selector.text import has_any_term, has_term


def market(question: str, category: str, *, slug: str = "") -> MarketSnapshot:
    return MarketSnapshot(
        market_id="m-1",
        question=question,
        category=category,
        event_group="group-1",
        end_time=None,
        volume_24h=1000.0,
        volume_7d=7000.0,
        liquidity=50000.0,
        last_price_yes=0.5,
        metadata={"slug": slug} if slug else {},
    )


def category_rule(question: str, category: str) -> float:
    m = market(question, category)
    return MarketScorer(FrameworkConfig())._category_adjustment(m, build_feature_vector(m))


class TestHasTerm:
    @pytest.mark.parametrize(
        ("text", "term"),
        [
            ("Will Tatum be ruled out tonight?", "out"),
            ("Will Tatum sit OUT?", "out"),
            ("Out: will Tatum miss the game?", "out"),
            ("Will City win the Champions League?", "champions league"),
            ("Will the game finish under 2.5 goals?", "under 2.5"),
            ("Will mail-in ballots pass 40%?", "mail-in"),
            ("Will Trump's team appeal?", "trump"),
            ("will-porto-win-europa-league-2026", "europa-league"),
        ],
    )
    def test_whole_words_and_phrases_match(self, text: str, term: str) -> None:
        assert has_term(text, term)

    @pytest.mark.parametrize(
        ("text", "term"),
        [
            ("What about the Lakers?", "out"),
            ("Will the Celtics win in a blowout?", "out"),
            ("Will the outcome be decided in overtime?", "out"),
            ("Will there be multiple centuries?", "ipl"),
            ("Will air pollution rules pass?", "poll"),
            ("Will Courtney Lee sign?", "court"),
            ("Will a trumpet solo open the show?", "trump"),
            ("Will the jury selection finish?", "election"),
            ("Will the game finish under 2.55 goals?", "under 2.5"),
            ("Will Portofino host the summit?", "porto"),
            ("anything", ""),
            ("anything", "   "),
        ],
    )
    def test_substrings_do_not_match(self, text: str, term: str) -> None:
        assert not has_term(text, term)

    def test_any_term(self) -> None:
        assert has_any_term("Will the Knicks win the series?", ("playoff", "series"))
        assert not has_any_term("Will the Knicks win?", ("playoff", "series"))
        assert not has_any_term("Will the Knicks win?", ())


class TestCategoryRules:
    @pytest.mark.parametrize(
        "question",
        [
            "What about the Lakers beating the Suns?",
            "Will the Celtics win in a blowout?",
            "Will the Nuggets outscore the Warriors?",
            "Will the Knicks win without a timeout left?",
        ],
    )
    def test_nba_out_substring_is_not_an_injury_signal(self, question: str) -> None:
        assert category_rule(question, "NBA") == 0.0

    @pytest.mark.parametrize(
        "question",
        ["Will Tatum be ruled out vs the Heat?", "Will Tatum be listed as questionable?", "Will an injury keep Tatum off the floor?"],
    )
    def test_nba_whole_word_still_counts(self, question: str) -> None:
        assert category_rule(question, "NBA") == pytest.approx(-0.020)

    def test_nba_playoff_forms_still_count(self) -> None:
        assert category_rule("Will the Knicks make the playoffs?", "NBA") == pytest.approx(0.025)
        assert category_rule("Will the Knicks win the playoff series?", "NBA") == pytest.approx(0.025)

    @pytest.mark.parametrize(
        ("question", "category"),
        [
            ("Will there be multiple centuries in the match?", "Cricket"),
            ("Will the captain be tossed from the game?", "Cricket"),
            ("Will Trump mention air pollution this week?", "Mentions"),
            ("Will Trump sit courtside this month?", "Mentions"),
            ("Will the derbyshire side win the cup?", "Soccer"),
            ("Will the game finish under 2.55 goals?", "Soccer"),
        ],
    )
    def test_other_rules_ignore_substrings(self, question: str, category: str) -> None:
        assert category_rule(question, category) == 0.0

    def test_other_rules_still_fire_on_whole_words(self) -> None:
        assert category_rule("Will Mumbai win in the IPL?", "Cricket") == pytest.approx(0.015)
        assert category_rule("Will Trump lead the next poll?", "Mentions") == pytest.approx(0.020)
        assert category_rule("Will Trump be indicted this month?", "Mentions") == pytest.approx(-0.020)
        assert category_rule("Will Arsenal win the derby?", "Soccer") == pytest.approx(0.020)
        assert category_rule("Will Inter finish under 2.5 goals?", "Soccer") == pytest.approx(0.010)


class TestOtherKeywordLists:
    @pytest.mark.parametrize(
        ("question", "expected"),
        [
            ("Will a trumpet solo open the Grammys?", "Music"),
            ("Will jury selection finish this week?", "Music"),
            ("Will Trump post about the debate?", "Mentions"),
            ("Will the 2028 election be called early?", "Elections"),
            ("Will the midterm elections see record turnout?", "Elections"),
            ("Will the NBA expand to Seattle?", "NBA"),
        ],
    )
    def test_category_detection_uses_whole_words(self, question: str, expected: str) -> None:
        assert PolymarketPublicClient._normalize_category("Music", question, {}) == expected

    def test_external_match_terms_use_whole_words(self) -> None:
        def signal(market_ref: str | None = None, match_terms: tuple[str, ...] = ()) -> ExternalSignal:
            return ExternalSignal(
                category="Soccer",
                source="s",
                probability_yes=0.5,
                market_ref=market_ref,
                match_terms=list(match_terms),
            )

        score = ExternalSignalEngine._match_score
        assert score(signal(match_terms=("porto",)), market("Will Portofino host the final?", "Soccer")) == 0.0
        assert score(signal(match_terms=("porto",)), market("Will Porto win the final?", "Soccer")) == pytest.approx(0.4)
        assert score(signal(market_ref="europa-league"), market("x", "Soccer", slug="neuropa-leagues")) == 0.0
        assert score(signal(market_ref="europa-league"), market("x", "Soccer", slug="uefa-europa-league-winner")) == pytest.approx(1.0)


class TestPlaceNamesCarryNoDirection:
    """A state name says where a question is about, not which outcome wins."""

    STATES = ("Pennsylvania", "Michigan", "Wisconsin", "Arizona", "Georgia")

    @pytest.mark.parametrize("state", STATES)
    def test_state_name_adds_nothing_to_the_category_rule(self, state: str) -> None:
        assert category_rule(f"Will Democrats win {state} in 2028?", "Elections") == 0.0
        assert category_rule(f"Will Republicans win {state} in 2028?", "Elections") == 0.0

    @pytest.mark.parametrize("state", STATES)
    def test_state_name_does_not_move_the_model(self, state: str) -> None:
        scorer = MarketScorer(FrameworkConfig())
        named = scorer.score(market(f"Will Democrats win {state} in 2028?", "Elections"))
        unnamed = scorer.score(market("Will Democrats win the state in 2028?", "Elections"))
        assert named.p_model_yes == unnamed.p_model_yes
        assert named.selected_side == unnamed.selected_side
        assert "category_rule" not in named.edge_drivers

    def test_opposite_questions_about_one_state_get_the_same_push(self) -> None:
        scorer = MarketScorer(FrameworkConfig())
        dem = scorer.score(market("Will Democrats win Arizona in 2028?", "Elections"))
        rep = scorer.score(market("Will Republicans win Arizona in 2028?", "Elections"))
        assert dem.edge_yes == rep.edge_yes == 0.0

    def test_turnout_rule_is_unchanged(self) -> None:
        assert category_rule("Will Georgia report over 35% early voting share?", "Elections") == pytest.approx(0.010)
