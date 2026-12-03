"""LangGraph state (see tasks/00-overview.md §4, tasks/06-S5 §6)."""

from __future__ import annotations

from typing import TypedDict

from .schemas import Paper, PaperSummary, UserProfile


class UserDigest(TypedDict, total=False):
    """Per-user channel within DigestState."""

    selected: list[Paper]        # 该用户 dedup + filter 后选中的论文
    report_markdown: str
    report_plaintext: str
    delivery_status: dict        # {"email": "ok"/"err:...", "ilink": ...}


class DigestState(TypedDict, total=False):
    run_date: str                                  # anchored to arXiv announcement day
    users: list[UserProfile]                       # active users (load_users)
    raw_candidates: list[Paper]                    # 全局抓取（分类并集，一次）
    summary_cache: dict[str, PaperSummary]         # arxiv_id -> 抽取结果，跨用户共享
    user_digests: dict[str, UserDigest]            # user_id -> per-user 结果
