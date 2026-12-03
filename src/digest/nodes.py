"""LangGraph node factories (S5: per-user fan-out).

Each factory captures injected dependencies (settings, source, llm, stores,
notifier factory) and returns a node callable of (state) -> partial-state
update. Graph logic never reads env directly (deps are injected in graph.py).

Pipeline shape (tasks/06-S5 §6):
    load_users -> fetch -> select_per_user -> summarize -> dispatch_per_user

Fetch + summarize run ONCE globally (cost does not grow with user count);
select + dispatch loop over users, isolating per-user failures.
"""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path

from config.settings import Settings

from . import report, tokens
from .filters import build_match_index, rank_from_index
from .schemas import Paper, UserProfile
from .sources import PaperSource
from .state import DigestState
from .summarizer import summarize_papers
from .users import UserStore

logger = logging.getLogger(__name__)


def make_load_users_node(user_store: UserStore):
    def load_users(state: DigestState) -> DigestState:
        users = user_store.load_active()
        logger.info("load_users: %d 个活跃用户", len(users))
        return {"users": users, "user_digests": {}}

    return load_users


def _resolve_categories(users: list[UserProfile], settings: Settings) -> list[str]:
    """Union of every user's categories (or the global default), order-preserving."""
    seen: set[str] = set()
    union: list[str] = []
    for user in users:
        cats = user.categories if user.categories else settings.categories
        for c in cats:
            if c not in seen:
                seen.add(c)
                union.append(c)
    return union


def make_fetch_node(source: PaperSource, settings: Settings):
    def fetch_papers(state: DigestState) -> DigestState:
        run_date = state["run_date"]
        categories = _resolve_categories(state.get("users", []), settings)
        papers = source.fetch(categories, run_date)
        logger.info("fetch: %d 篇候选（分类并集 %s）", len(papers), categories)
        return {"raw_candidates": papers}

    return fetch_papers


def _user_keyword_weights(
    user: UserProfile, settings: Settings
) -> tuple[dict[str, float], float]:
    """Resolve one user's effective ``{keyword: weight}`` map + ``min_score``.

    Custom groups => each group's keywords map to that group's weight (same word
    across groups takes the max). No groups => flatten the global weighted
    template (keyword override > group default > 1.0). See S6.1.
    """
    if user.keyword_groups:
        weights: dict[str, float] = {}
        for g in user.keyword_groups:
            for kw in g.keywords:
                weights[kw] = max(weights.get(kw, g.weight), g.weight)
        return weights, user.min_score

    weights = {}
    for group, kws in settings.keyword_groups.items():
        gw = settings.group_weights.get(group, 1.0)
        for kw in kws:
            weights[kw] = settings.keyword_weights.get(kw, gw)
    return weights, settings.filter_min_score


def make_select_node(settings: Settings, store_factory):
    """Per-user dedup (own seen) + filter (own groups, own length tier).

    S6.1: each distinct keyword is compiled + matched ONCE across all users
    (build_match_index), then every user aggregates cheaply by group weight.
    """

    def select_per_user(state: DigestState) -> DigestState:
        raw = state.get("raw_candidates", [])
        user_digests = dict(state.get("user_digests", {}))
        users = state.get("users", [])

        # Resolve every user's effective weights once, then compile + match the
        # UNION of distinct keywords a single time over all candidates.
        per_user: dict[str, tuple[dict[str, float], float]] = {}
        all_keywords: set[str] = set()
        for user in users:
            weights, min_score = _user_keyword_weights(user, settings)
            per_user[user.user_id] = (weights, min_score)
            all_keywords.update(weights)
        match_index = build_match_index(raw, all_keywords)
        logger.info(
            "select: 匹配索引构建一次（候选 %d, 去重关键词 %d, 用户 %d）",
            len(raw), len(all_keywords), len(users),
        )

        for user in users:
            uid = user.user_id
            try:
                store = store_factory(uid)
                kept = [p for p in raw if not store.is_seen(p.arxiv_id)]
                weights, min_score = per_user[uid]
                ranked = rank_from_index(
                    kept,
                    match_index,
                    weights,
                    min_score=min_score,
                    top_n=settings.tier_top_n(user.length),
                )
                selected = [r.paper for r in ranked]
                # Per-user score + matched keywords; cannot live on the shared
                # summary_cache since each user weights keywords differently.
                ranking = {r.paper.arxiv_id: (r.score, r.matched) for r in ranked}
                user_digests[uid] = {
                    **user_digests.get(uid, {}),
                    "selected": selected,
                    "ranking": ranking,
                }
                logger.info(
                    "select[%s]: %d 篇（候选 %d, 去已见后 %d, 档位 %s）",
                    uid, len(selected), len(raw), len(kept), user.length.value,
                )
            except Exception:
                logger.exception("select[%s]: 失败，跳过该用户", uid)
                user_digests[uid] = {**user_digests.get(uid, {}), "selected": []}
        return {"user_digests": user_digests}

    return select_per_user


def make_summarize_node(llm, max_concurrency: int = 8):
    """Summarize the UNION of all users' selected papers exactly once."""

    def summarize_node(state: DigestState) -> DigestState:
        user_digests = state.get("user_digests", {})
        union: dict[str, Paper] = {}
        total_selected = 0
        for ud in user_digests.values():
            for paper in ud.get("selected", []):
                total_selected += 1
                union.setdefault(paper.arxiv_id, paper)

        papers = list(union.values())
        summaries = summarize_papers(papers, llm, max_concurrency=max_concurrency)
        summary_cache = {s.arxiv_id: s for s in summaries}
        logger.info(
            "summarize: 抽取 %d 篇（去重前 %d 篇待抽，跨用户去重）",
            len(papers), total_selected,
        )
        return {"summary_cache": summary_cache}

    return summarize_node


def make_dispatch_node(settings: Settings, store_factory, notifier_factory):
    """Per-user assemble + deliver + persist (from the shared summary_cache)."""

    def dispatch_per_user(state: DigestState) -> DigestState:
        run_date = state["run_date"]
        summary_cache = state.get("summary_cache", {})
        user_digests = dict(state.get("user_digests", {}))

        for user in state.get("users", []):
            uid = user.user_id
            try:
                ud = dict(user_digests.get(uid, {}))
                selected = ud.get("selected", [])
                ranking = ud.get("ranking", {})
                user_summaries = [
                    summary_cache[p.arxiv_id]
                    for p in selected
                    if p.arxiv_id in summary_cache
                ]

                if not user_summaries and settings.empty_result_strategy == "skip":
                    logger.info("dispatch[%s]: 无相关论文，按 skip 策略不投递", uid)
                    ud["delivery_status"] = {}
                    user_digests[uid] = ud
                    continue

                md = report.build_markdown(
                    user_summaries, run_date, sort_by=user.sort_by, scores=ranking
                )
                txt = report.build_plaintext(
                    user_summaries, run_date, sort_by=user.sort_by, scores=ranking
                )

                # S6: gated self-service footer. Only whitelisted users
                # (self_service=True) get prefs/unsubscribe links, and only when
                # the prefs web is configured (secret + public base url).
                unsub_url: str | None = None
                if user.self_service and settings.prefs_web_enabled:
                    token = tokens.sign(uid, settings.pref_token_secret)
                    base = settings.public_base_url
                    prefs_url = f"{base}/prefs?token={token}"
                    unsub_url = f"{base}/unsubscribe?token={token}"
                    md, txt = report.append_footer(md, txt, prefs_url, unsub_url)

                ud["report_markdown"] = md
                ud["report_plaintext"] = txt

                attachment_path = (
                    _write_report_file(md, f"{run_date}-{uid}") if user_summaries else None
                )
                subject = f"论文日报 · {run_date}"
                status: dict[str, str] = {}
                notifiers = notifier_factory(user)
                for name, notifier in notifiers:
                    try:
                        notifier.send(
                            subject=subject,
                            markdown=md,
                            plaintext=txt,
                            attachment_path=attachment_path,
                            list_unsubscribe_url=unsub_url,
                        )
                        status[name] = "ok"
                        logger.info("dispatch[%s][%s]: ok", uid, name)
                    except Exception as exc:  # isolate per-channel
                        status[name] = f"err:{exc}"
                        logger.error(
                            "dispatch[%s][%s]: 失败 %s", uid, name, exc, exc_info=True
                        )
                if not notifiers:
                    logger.warning("dispatch[%s]: 该用户无可用投递渠道", uid)
                ud["delivery_status"] = status

                # Persist per-user: archive always; skip seen-marking if every
                # configured channel failed (re-deliverable next run).
                store = store_factory(uid)
                store.archive_summaries(user_summaries, run_date)
                all_failed = bool(status) and all(v != "ok" for v in status.values())
                if all_failed:
                    logger.warning(
                        "dispatch[%s]: 全渠道投递失败，跳过 seen 标记（次日可重投）", uid
                    )
                else:
                    store.mark_seen([p.arxiv_id for p in selected])

                user_digests[uid] = ud
            except Exception:
                logger.exception("dispatch[%s]: 失败，跳过该用户", uid)
        return {"user_digests": user_digests}

    return dispatch_per_user


def _write_report_file(markdown: str, label: str) -> str:
    path = Path(tempfile.gettempdir()) / f"paper-daily-{label}.md"
    path.write_text(markdown, encoding="utf-8")
    return str(path)
