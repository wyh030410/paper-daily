"""Assemble PaperSummary list into markdown + plaintext digest.

Two layouts, chosen per user via ``sort_by``:
  * ``category`` (default) — group by primary arXiv category, first-appearance
    order, matching the historical behaviour.
  * ``score`` — one flat list ordered by relevance (weighted score) desc.

When per-paper scores are supplied, each entry also shows its relevance score
and the keywords that hit (shown in both layouts).
"""

from __future__ import annotations

from collections import OrderedDict

from .schemas import PaperSummary, SortMode

_NO_CATEGORY = "其他"
_EMPTY_NOTICE = "今日无相关更新。"

# Per-paper scoring detail keyed by arxiv_id: (score, matched keywords).
Scores = dict[str, "tuple[float, list[str]]"]


def _primary_category(s: PaperSummary) -> str:
    return s.categories[0] if s.categories else _NO_CATEGORY


def _group_by_category(
    summaries: list[PaperSummary],
) -> "OrderedDict[str, list[PaperSummary]]":
    """Group by primary category, preserving first-appearance order."""
    groups: OrderedDict[str, list[PaperSummary]] = OrderedDict()
    for s in summaries:
        groups.setdefault(_primary_category(s), []).append(s)
    return groups


def _score_of(s: PaperSummary, scores: Scores | None) -> float:
    return scores.get(s.arxiv_id, (0.0, []))[0] if scores else 0.0


def _meta_md(s: PaperSummary, scores: Scores | None) -> str | None:
    """Markdown relevance/hit line for one paper, or None when no detail."""
    if not scores or s.arxiv_id not in scores:
        return None
    score, matched = scores[s.arxiv_id]
    line = f"**相关度 {score:g}**"
    if matched:
        line += f" · 命中：{', '.join(matched)}"
    return line


def build_markdown(
    summaries: list[PaperSummary],
    run_date: str,
    *,
    sort_by: SortMode = SortMode.category,
    scores: Scores | None = None,
) -> str:
    if not summaries:
        return f"# 论文日报 · {run_date}\n\n{_EMPTY_NOTICE}\n"

    intro = f"今日相关论文 {len(summaries)} 篇"
    intro += "（按相关度排序）。" if sort_by == SortMode.score else "。"
    lines = [f"# 论文日报 · {run_date}", "", intro, ""]

    def emit(items: list[PaperSummary]) -> None:
        for s in items:
            lines.append(f"### [{s.title}]({s.link})")
            lines.append("")
            meta = _meta_md(s, scores)
            if meta:
                lines.append(meta)
                lines.append("")
            lines.append(s.core_contribution)
            lines.append("")

    if sort_by == SortMode.score:
        ordered = sorted(
            summaries, key=lambda s: _score_of(s, scores), reverse=True
        )  # stable: ties keep feed order
        emit(ordered)
    else:
        for category, items in _group_by_category(summaries).items():
            lines.append(f"## {category}（{len(items)} 篇）")
            lines.append("")
            emit(items)
    return "\n".join(lines)


def append_footer(
    markdown: str, plaintext: str, prefs_url: str, unsub_url: str
) -> tuple[str, str]:
    """Append the S6 self-service footer (preference + unsubscribe links).

    Pure string assembly — token signing happens upstream in the dispatch node
    so this stays presentation-only and easy to test.
    """
    md = (
        f"{markdown}\n\n---\n\n"
        f"[管理偏好]({prefs_url}) · [退订]({unsub_url})\n"
    )
    txt = (
        f"{plaintext}\n\n—\n"
        f"管理偏好：{prefs_url}\n"
        f"退订：{unsub_url}\n"
    )
    return md, txt


def build_plaintext(
    summaries: list[PaperSummary],
    run_date: str,
    *,
    sort_by: SortMode = SortMode.category,
    scores: Scores | None = None,
) -> str:
    if not summaries:
        return f"论文日报 · {run_date}\n\n{_EMPTY_NOTICE}"

    if sort_by == SortMode.score:
        summaries = sorted(
            summaries, key=lambda s: _score_of(s, scores), reverse=True
        )  # stable: ties keep feed order
    lines = [f"论文日报 · {run_date}（{len(summaries)} 篇）", ""]
    for i, s in enumerate(summaries, 1):
        if scores and s.arxiv_id in scores:
            score, matched = scores[s.arxiv_id]
            lines.append(f"{i}. [{score:g}] {s.title}")
            if matched:
                lines.append(f"   命中：{', '.join(matched)}")
        else:
            lines.append(f"{i}. {s.title}")
        lines.append(f"   贡献：{s.core_contribution}")
        lines.append(f"   {s.link}")
        lines.append("")
    return "\n".join(lines)
