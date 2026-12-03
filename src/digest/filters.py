"""Deterministic keyword filtering (pure functions, no network / no LLM).

S0: keep a paper if it hits any keyword in any group; score = number of
distinct keyword hits (used later for top-N truncation). Case-insensitive,
matched on word boundaries so "RL" does not match "world".

S4.1: weighted scoring + minimum-score threshold. Each matched keyword
contributes a weight (keyword override > group default > 1.0); a paper is
kept only when its weighted score is >= ``min_score``. This lets noisy
directions (e.g. "harness", whose terms are non-standard / generic) be
down-weighted so a lone weak hit is dropped unless a second signal supports
it. Defaults (no weights, ``min_score=1.0``) reproduce the S0 behaviour
exactly: weights are all 1.0, so the weighted score equals the hit count and
"keep if >= 1 hit" is unchanged.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .schemas import Paper


def _compile_keyword(keyword: str) -> re.Pattern[str]:
    """Build a case-insensitive, word-boundary regex for one keyword phrase.

    Internal whitespace is treated flexibly (one-or-more spaces / hyphen),
    so "multi agent", "multi-agent" and "multi  agent" all match. A trailing
    plural ("s" / "es") on the last token is tolerated.
    """
    tokens = re.split(r"[\s-]+", keyword.strip())
    body = r"[\s-]+".join(re.escape(tok) for tok in tokens if tok)
    # Optional plural suffix: "agent" also matches "agents", "harness" matches
    # "harnesses". Still word-bounded, so "RL" does not match "world".
    return re.compile(rf"(?<!\w){body}(?:e?s)?(?!\w)", re.IGNORECASE)


@dataclass(frozen=True)
class FilterResult:
    paper: Paper
    score: float               # weighted sum of distinct keyword hits
    matched: list[str]         # the keyword phrases that hit


def _build_patterns(
    keyword_groups: dict[str, list[str]],
) -> list[tuple[str, str, re.Pattern[str]]]:
    """Precompile keywords into ``(group, keyword, pattern)`` triples.

    The group name is carried so weights can be resolved per match.
    """
    patterns: list[tuple[str, str, re.Pattern[str]]] = []
    for group, keywords in keyword_groups.items():
        for kw in keywords:
            patterns.append((group, kw, _compile_keyword(kw)))
    return patterns


def _resolve_weight(
    group: str,
    keyword: str,
    group_weights: dict[str, float] | None,
    keyword_weights: dict[str, float] | None,
) -> float:
    """Weight for one matched keyword: keyword override > group > 1.0."""
    if keyword_weights and keyword in keyword_weights:
        return keyword_weights[keyword]
    if group_weights and group in group_weights:
        return group_weights[group]
    return 1.0


def score_paper(
    paper: Paper,
    patterns: list[tuple[str, str, re.Pattern[str]]],
    *,
    group_weights: dict[str, float] | None = None,
    keyword_weights: dict[str, float] | None = None,
) -> FilterResult:
    """Score one paper against precompiled keyword patterns.

    Score is the weighted sum over distinct matched keywords. With no
    weights supplied every weight is 1.0, so the score equals the hit count.
    """
    haystack = f"{paper.title}\n{paper.abstract}"
    matched: list[str] = []
    score = 0.0
    for group, kw, pat in patterns:
        if pat.search(haystack):
            matched.append(kw)
            score += _resolve_weight(group, kw, group_weights, keyword_weights)
    return FilterResult(paper=paper, score=score, matched=matched)


def build_match_index(
    papers: list[Paper], keywords: set[str]
) -> dict[str, set[str]]:
    """Compile each DISTINCT keyword once, search each paper once.

    Returns ``{arxiv_id: {keywords that hit}}``. This is the de-duplicated core
    for multi-user scoring (S6.1): when many users share keywords, the regex is
    compiled and matched a single time, then each user aggregates cheaply via
    ``score_from_index``.
    """
    compiled = {kw: _compile_keyword(kw) for kw in keywords}
    index: dict[str, set[str]] = {}
    for p in papers:
        haystack = f"{p.title}\n{p.abstract}"
        index[p.arxiv_id] = {kw for kw, pat in compiled.items() if pat.search(haystack)}
    return index


@dataclass(frozen=True)
class RankedPaper:
    paper: Paper
    score: float               # weighted sum of the user's matched keywords
    matched: list[str]         # those keywords, by weight desc then name


def rank_from_index(
    papers: list[Paper],
    match_index: dict[str, set[str]],
    keyword_weights: dict[str, float],
    *,
    min_score: float = 1.0,
    top_n: int | None = None,
) -> list[RankedPaper]:
    """Aggregate one user's weighted score + matched keywords from the index.

    ``keyword_weights`` maps each keyword the user cares about to its weight.
    A paper's score is the sum of weights of its matched keywords that the user
    cares about; kept when ``>= min_score``, sorted by score desc (stable, so
    ties keep feed order), truncated to ``top_n``. Each kept paper also carries
    the keywords that hit, ordered by weight desc (then name) for display.
    """
    ranked: list[RankedPaper] = []
    for p in papers:
        hits = match_index.get(p.arxiv_id, frozenset()) & keyword_weights.keys()
        score = sum(keyword_weights[k] for k in hits)
        if score >= min_score:
            matched = sorted(hits, key=lambda k: (-keyword_weights[k], k))
            ranked.append(RankedPaper(paper=p, score=score, matched=matched))
    ranked.sort(key=lambda r: r.score, reverse=True)  # stable: ties keep order
    if top_n is not None:
        ranked = ranked[:top_n]
    return ranked


def score_from_index(
    papers: list[Paper],
    match_index: dict[str, set[str]],
    keyword_weights: dict[str, float],
    *,
    min_score: float = 1.0,
    top_n: int | None = None,
) -> list[Paper]:
    """Papers-only view of :func:`rank_from_index` (kept for older callers)."""
    return [
        r.paper
        for r in rank_from_index(
            papers, match_index, keyword_weights, min_score=min_score, top_n=top_n
        )
    ]


def filter_papers(
    papers: list[Paper],
    keyword_groups: dict[str, list[str]],
    top_n: int | None = None,
    *,
    group_weights: dict[str, float] | None = None,
    keyword_weights: dict[str, float] | None = None,
    min_score: float = 1.0,
) -> list[Paper]:
    """Filter to keyword-relevant papers, then truncate to top_n.

    A paper is kept when its weighted score is >= ``min_score``. Results are
    sorted by score (desc); ties keep original feed order (stable sort). If
    ``top_n`` is given, truncate to the first ``top_n`` after sorting.

    Defaults (no weights, ``min_score=1.0``) reproduce the S0 "keep if >= 1
    distinct hit" behaviour, since unweighted score == hit count.
    """
    patterns = _build_patterns(keyword_groups)
    scored = [
        score_paper(
            p,
            patterns,
            group_weights=group_weights,
            keyword_weights=keyword_weights,
        )
        for p in papers
    ]
    relevant = [r for r in scored if r.score >= min_score]
    relevant.sort(key=lambda r: r.score, reverse=True)  # stable: ties keep order
    if top_n is not None:
        relevant = relevant[:top_n]
    return [r.paper for r in relevant]
