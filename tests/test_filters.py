"""Unit tests for the pure keyword filter (no network / no LLM)."""

import pytest

import digest.filters as filters_mod
from digest.filters import (
    build_match_index,
    filter_papers,
    rank_from_index,
    score_from_index,
    score_paper,
    _build_patterns,
)
from digest.schemas import Paper

KEYWORDS = {
    "agent": ["agent", "multi-agent", "tool use"],
    "rl": ["reinforcement learning", "RL", "PPO"],
    "harness": ["harness", "scaffolding"],
}


def _paper(pid: str, title: str, abstract: str = "") -> Paper:
    return Paper(
        arxiv_id=pid,
        title=title,
        abstract=abstract,
        link=f"https://arxiv.org/abs/{pid}",
        announced_date="2026-06-15",
    )


def test_hit_keeps_paper():
    papers = [_paper("1", "A study of agent frameworks")]
    assert len(filter_papers(papers, KEYWORDS)) == 1


def test_no_hit_drops_paper():
    papers = [_paper("1", "A study of protein folding in yeast")]
    assert filter_papers(papers, KEYWORDS) == []


def test_word_boundary_no_false_positive():
    # "RL" must not match inside "world"; "agent" must not match "agents'..."? -> it should match agent stem boundary
    papers = [_paper("1", "Understanding the world model", "purely about worlds")]
    assert filter_papers(papers, KEYWORDS) == []


def test_case_insensitive():
    papers = [_paper("1", "REINFORCEMENT LEARNING at scale")]
    assert len(filter_papers(papers, KEYWORDS)) == 1


def test_hyphen_and_space_flex():
    patterns = _build_patterns(KEYWORDS)
    # "multi-agent" keyword should match "multi agent" text and vice versa
    p1 = score_paper(_paper("1", "a multi agent system"), patterns)
    p2 = score_paper(_paper("2", "a multi-agent system"), patterns)
    assert p1.score > 0 and p2.score > 0


def test_abstract_is_searched():
    papers = [_paper("1", "Generic title", "we use PPO to optimize policies")]
    assert len(filter_papers(papers, KEYWORDS)) == 1


def test_score_counts_distinct_keywords():
    patterns = _build_patterns(KEYWORDS)
    r = score_paper(
        _paper("1", "agent with reinforcement learning", "uses a harness"), patterns
    )
    assert r.score == 3
    assert set(r.matched) == {"agent", "reinforcement learning", "harness"}


def test_top_n_truncation_and_ordering():
    papers = [
        _paper("low", "agent"),                                  # score 1
        _paper("high", "agent reinforcement learning harness"),  # score 3
        _paper("mid", "agent PPO"),                              # score 2
    ]
    kept = filter_papers(papers, KEYWORDS, top_n=2)
    assert [p.arxiv_id for p in kept] == ["high", "mid"]


def test_top_n_tie_keeps_feed_order():
    papers = [
        _paper("first", "agent"),
        _paper("second", "harness"),
    ]
    kept = filter_papers(papers, KEYWORDS, top_n=5)
    assert [p.arxiv_id for p in kept] == ["first", "second"]


# --- S4.1: weighted scoring + min_score threshold -------------------------
#
# Mirrors the production seed (config/keywords.yaml): the noisy "harness"
# group is down-weighted to 0.5, so a lone generic hit (0.5) falls below the
# 1.0 threshold; high-precision multi-word terms are pinned back to 1.0.

WEIGHTED_KEYWORDS = {
    "agent": ["agent", "multi-agent", "tool use"],
    "rl": ["reinforcement learning", "PPO"],
    "harness": ["harness", "scaffolding", "evaluation harness", "tool harness"],
}
GROUP_WEIGHTS = {"agent": 1.0, "rl": 1.0, "harness": 0.5}
KEYWORD_WEIGHTS = {"evaluation harness": 1.0, "tool harness": 1.0}


def _weighted_filter(papers, **kw):
    return filter_papers(
        papers,
        WEIGHTED_KEYWORDS,
        group_weights=GROUP_WEIGHTS,
        keyword_weights=KEYWORD_WEIGHTS,
        min_score=1.0,
        **kw,
    )


def test_score_paper_is_weighted_sum():
    patterns = _build_patterns(WEIGHTED_KEYWORDS)
    r = score_paper(
        _paper("1", "an agent harness"),
        patterns,
        group_weights=GROUP_WEIGHTS,
        keyword_weights=KEYWORD_WEIGHTS,
    )
    assert r.score == pytest.approx(1.5)  # agent 1.0 + harness 0.5
    assert set(r.matched) == {"agent", "harness"}


def test_harness_only_generic_hit_is_dropped():
    # Lone generic harness term scores 0.5 < 1.0 -> dropped as noise.
    papers = [_paper("1", "A new harness for testing software")]
    assert _weighted_filter(papers) == []


def test_harness_precise_term_survives():
    # "evaluation harness" pinned to 1.0 (also trips generic "harness" 0.5).
    papers = [_paper("1", "An evaluation harness for language models")]
    assert [p.arxiv_id for p in _weighted_filter(papers)] == ["1"]


def test_harness_plus_agent_survives():
    papers = [_paper("1", "An agent with a custom harness")]  # 1.0 + 0.5 = 1.5
    assert [p.arxiv_id for p in _weighted_filter(papers)] == ["1"]


def test_two_generic_harness_hits_accumulate_over_threshold():
    papers = [_paper("1", "harness and scaffolding for evaluation")]  # 0.5 + 0.5
    assert [p.arxiv_id for p in _weighted_filter(papers)] == ["1"]


def test_agent_rl_unaffected_by_weighting():
    # Full-weight directions behave exactly as before (single hit kept).
    papers = [
        _paper("a", "a study of agent behaviour"),
        _paper("r", "reinforcement learning at scale"),
    ]
    kept = {p.arxiv_id for p in _weighted_filter(papers)}
    assert kept == {"a", "r"}


def test_defaults_reproduce_unweighted_behaviour():
    # No weights + default min_score == old "keep if >= 1 hit".
    papers = [_paper("1", "harness"), _paper("2", "protein folding")]
    assert [p.arxiv_id for p in filter_papers(papers, KEYWORDS)] == ["1"]


# Regression set: representative labelled papers. Append real false
# positives / false negatives from post-launch manual review here — this is
# the "before vs after" baseline S4.1 acceptance calls for.
REGRESSION_CASES = [
    # (id, title, abstract, expected_kept, note)
    ("agent-tp", "LLM agent for code repair", "", True, "agent true positive"),
    ("rl-tp", "GRPO-free policy optimization", "we apply PPO", True, "rl true positive"),
    ("harness-precise-tp", "An evaluation harness for agents", "", True, "precise harness term"),
    ("harness-noise-fp", "A wiring harness fault detector", "", False, "generic 'harness' noise"),
    ("scaffold-noise-fp", "Scaffolding proteins in cell biology", "", False, "generic 'scaffolding' noise"),
    ("offtopic", "Quantum error correction thresholds", "", False, "unrelated"),
]


@pytest.mark.parametrize(
    "pid,title,abstract,expected_kept,note",
    REGRESSION_CASES,
    ids=[c[0] for c in REGRESSION_CASES],
)
def test_filter_regression_set(pid, title, abstract, expected_kept, note):
    kept = _weighted_filter([_paper(pid, title, abstract)])
    assert bool(kept) is expected_kept, note


# --- S6.1: de-duplicated match index + per-user index scoring -------------

def test_match_index_records_hits_per_paper():
    papers = [_paper("a", "an agent paper"), _paper("b", "about PPO")]
    idx = build_match_index(papers, {"agent", "PPO", "harness"})
    assert idx["a"] == {"agent"}
    assert idx["b"] == {"PPO"}


def test_match_index_compiles_each_distinct_keyword_once(monkeypatch):
    calls: list[str] = []
    real = filters_mod._compile_keyword

    def counting(kw):
        calls.append(kw)
        return real(kw)

    monkeypatch.setattr(filters_mod, "_compile_keyword", counting)
    build_match_index([_paper("a", "agent"), _paper("b", "agent")], {"agent", "PPO"})
    # Two distinct keywords => two compilations, regardless of paper count.
    assert sorted(calls) == ["PPO", "agent"]


def test_score_from_index_sums_group_weights():
    papers = [_paper("a", "agent harness")]
    idx = build_match_index(papers, {"agent", "harness"})
    kept = score_from_index(
        papers, idx, {"agent": 1.0, "harness": 0.5}, min_score=1.0
    )
    assert [p.arxiv_id for p in kept] == ["a"]  # 1.0 + 0.5 = 1.5 >= 1.0


def test_score_from_index_threshold_drops_low():
    papers = [_paper("a", "harness")]
    idx = build_match_index(papers, {"harness"})
    assert score_from_index(papers, idx, {"harness": 0.5}, min_score=1.0) == []


def test_score_from_index_top_n_and_tie_order():
    papers = [
        _paper("low", "agent"),                 # 1.0
        _paper("high", "agent reinforcement"),  # 2.0
        _paper("tie", "agent"),                 # 1.0 (ties with 'low', keeps order)
    ]
    idx = build_match_index(papers, {"agent", "reinforcement"})
    weights = {"agent": 1.0, "reinforcement": 1.0}
    kept = score_from_index(papers, idx, weights, min_score=1.0, top_n=2)
    assert [p.arxiv_id for p in kept] == ["high", "low"]


def test_score_from_index_ignores_keywords_user_does_not_care_about():
    papers = [_paper("a", "agent harness")]
    idx = build_match_index(papers, {"agent", "harness"})
    # User only weights "harness"; "agent" hit is ignored.
    kept = score_from_index(papers, idx, {"harness": 0.5}, min_score=1.0)
    assert kept == []


# --- rank_from_index: score + matched keywords for display ----------------

def test_rank_from_index_carries_score_and_matched():
    papers = [_paper("a", "agent harness")]
    idx = build_match_index(papers, {"agent", "harness"})
    ranked = rank_from_index(papers, idx, {"agent": 1.0, "harness": 0.5}, min_score=1.0)
    assert len(ranked) == 1
    assert ranked[0].paper.arxiv_id == "a"
    assert ranked[0].score == pytest.approx(1.5)
    # Matched keywords ordered by weight desc (agent 1.0 before harness 0.5).
    assert ranked[0].matched == ["agent", "harness"]


def test_rank_from_index_matched_ties_break_by_name():
    papers = [_paper("a", "reinforcement learning agent")]
    idx = build_match_index(papers, {"agent", "reinforcement learning"})
    ranked = rank_from_index(
        papers, idx, {"agent": 1.0, "reinforcement learning": 1.0}, min_score=1.0
    )
    # Equal weights -> alphabetical: "agent" before "reinforcement learning".
    assert ranked[0].matched == ["agent", "reinforcement learning"]


def test_rank_from_index_threshold_and_top_n_match_score_view():
    papers = [
        _paper("low", "agent"),                 # 1.0
        _paper("high", "agent reinforcement"),  # 2.0
        _paper("tie", "agent"),                 # 1.0 ties with 'low'
    ]
    idx = build_match_index(papers, {"agent", "reinforcement"})
    weights = {"agent": 1.0, "reinforcement": 1.0}
    ranked = rank_from_index(papers, idx, weights, min_score=1.0, top_n=2)
    assert [r.paper.arxiv_id for r in ranked] == ["high", "low"]
    # The papers-only wrapper stays consistent with the detailed ranking.
    assert [r.paper.arxiv_id for r in ranked] == [
        p.arxiv_id
        for p in score_from_index(papers, idx, weights, min_score=1.0, top_n=2)
    ]


def test_plural_suffix_is_tolerated():
    """"agent" hits "agents", "harness" hits "harnesses"; still word-bounded."""
    from digest.filters import _compile_keyword

    assert _compile_keyword("agent").search("LLM agents are everywhere")
    assert _compile_keyword("llm agent").search("We study LLM-agents in the wild")
    assert _compile_keyword("harness").search("comparing evaluation harnesses")
    assert _compile_keyword("RL").search("world models") is None
    assert _compile_keyword("agent").search("a reagent kit") is None
    assert _compile_keyword("agent").search("agentic workflows") is None
