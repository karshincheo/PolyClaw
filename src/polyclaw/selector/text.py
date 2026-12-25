"""Whole-word keyword matching for the selector's keyword rules."""

from __future__ import annotations

import re
from collections.abc import Iterable
from functools import cache


@cache
def _term_pattern(term: str) -> re.Pattern[str]:
    # A term matches only when no letter, digit or underscore touches either
    # end. So "out" matches "ruled out" but not "about" or "blowout", and
    # "under 2.5" does not match "under 2.55".
    return re.compile(rf"(?<!\w){re.escape(term)}(?!\w)", re.IGNORECASE)


def has_term(text: str, term: str) -> bool:
    """True when ``term`` appears in ``text`` as a whole word or whole phrase.

    Matching ignores case. An empty term never matches.
    """
    term = term.strip()
    return bool(term) and _term_pattern(term).search(text) is not None


def has_any_term(text: str, terms: Iterable[str]) -> bool:
    """True when at least one of ``terms`` appears in ``text`` as a whole word or phrase."""
    return any(has_term(text, term) for term in terms)
