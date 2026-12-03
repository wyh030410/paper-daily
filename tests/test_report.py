"""Report assembly: category grouping vs score sort, score/hit display."""

from digest.report import build_markdown, build_plaintext
from digest.schemas import PaperSummary, SortMode


def _summary(aid, title, category, contribution="贡献内容"):
    return PaperSummary(
        arxiv_id=aid,
        title=title,
        link=f"https://arxiv.org/abs/{aid}",
        categories=[category],
        core_contribution=contribution,
    )


SUMMARIES = [
    _summary("a", "Alpha agent", "cs.AI"),
    _summary("b", "Beta net", "cs.LG"),
    _summary("c", "Gamma agent", "cs.AI"),
]
SCORES = {
    "a": (1.5, ["agent", "harness"]),
    "b": (3.0, ["reinforcement learning"]),
    "c": (2.0, ["agent"]),
}


def test_empty_unchanged():
    assert "今日无相关更新" in build_markdown([], "2026-06-21")
    assert "今日无相关更新" in build_plaintext([], "2026-06-21")


def test_no_scores_reproduces_category_grouping():
    md = build_markdown(SUMMARIES, "2026-06-21")
    assert "## cs.AI（2 篇）" in md
    assert "## cs.LG（1 篇）" in md
    assert "相关度" not in md  # no meta line when no scores supplied


def test_category_mode_shows_score_and_hits():
    md = build_markdown(
        SUMMARIES, "2026-06-21", sort_by=SortMode.category, scores=SCORES
    )
    # Still grouped by category...
    assert "## cs.AI（2 篇）" in md
    # ...but each paper now carries its relevance + hit keywords.
    assert "**相关度 1.5** · 命中：agent, harness" in md
    assert "**相关度 3**" in md  # %g trims trailing .0


def test_score_mode_is_flat_and_sorted_desc():
    md = build_markdown(
        SUMMARIES, "2026-06-21", sort_by=SortMode.score, scores=SCORES
    )
    assert "按相关度排序" in md
    assert "## cs.AI" not in md  # flat: no category headers
    # Highest score (b=3.0) first, then c=2.0, then a=1.5.
    order = [md.index(t) for t in ("Beta net", "Gamma agent", "Alpha agent")]
    assert order == sorted(order)


def test_plaintext_score_mode_shows_score_prefix_and_hits():
    txt = build_plaintext(
        SUMMARIES, "2026-06-21", sort_by=SortMode.score, scores=SCORES
    )
    lines = txt.splitlines()
    # First enumerated entry is the top-scored paper.
    assert lines[2] == "1. [3] Beta net"
    assert "   命中：reinforcement learning" in txt


def test_empty_matched_omits_hit_segment():
    scores = {"a": (1.5, []), "b": (3.0, []), "c": (2.0, [])}
    md = build_markdown(SUMMARIES, "2026-06-21", scores=scores)
    assert "**相关度 1.5**" in md
    assert "命中：" not in md
