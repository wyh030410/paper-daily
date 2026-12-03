"""Paper sources (Strategy pattern).

PaperSource is the abstract interface; RssDailySource is the default for
"today's new papers" via arXiv RSS/Atom feeds. ApiSearchSource (search API,
backup) is deferred to S4.

Polite crawling: custom User-Agent + >=3s between per-category requests
(see tasks/00-overview.md §7).
"""

from __future__ import annotations

import time
from abc import ABC, abstractmethod

import feedparser
import httpx

from .schemas import Paper, normalize_arxiv_id

# Current endpoint; verify against info.arxiv.org/help/rss.html (changes over time).
RSS_ENDPOINT = "https://rss.arxiv.org/rss/{category}"
MIN_REQUEST_INTERVAL_SEC = 3.0


class PaperSource(ABC):
    """Abstract source of candidate papers."""

    @abstractmethod
    def fetch(self, categories: list[str], run_date: str) -> list[Paper]:
        """Return candidate papers for the given categories / announcement day."""
        raise NotImplementedError


class RssDailySource(PaperSource):
    """Fetch today's new papers from arXiv per-category RSS feeds."""

    def __init__(
        self,
        user_agent: str,
        *,
        endpoint: str = RSS_ENDPOINT,
        min_interval_sec: float = MIN_REQUEST_INTERVAL_SEC,
        timeout_sec: float = 30.0,
    ) -> None:
        self._user_agent = user_agent
        self._endpoint = endpoint
        self._min_interval = min_interval_sec
        self._timeout = timeout_sec

    def fetch(self, categories: list[str], run_date: str) -> list[Paper]:
        papers: list[Paper] = []
        for i, category in enumerate(categories):
            if i > 0:
                time.sleep(self._min_interval)  # polite crawling between categories
            raw = self._fetch_category(category)
            papers.extend(parse_feed(raw, fallback_date=run_date))
        return merge_duplicates(papers)

    def _fetch_category(self, category: str) -> bytes:
        url = self._endpoint.format(category=category)
        headers = {"User-Agent": self._user_agent}
        resp = httpx.get(url, headers=headers, timeout=self._timeout, follow_redirects=True)
        resp.raise_for_status()
        return resp.content


def parse_feed(raw: bytes | str, *, fallback_date: str) -> list[Paper]:
    """Parse an arXiv RSS/Atom feed into Paper objects (pure, no network).

    Kept module-level so tests can feed local sample XML without hitting the
    network (see tests/test_sources.py).
    """
    parsed = feedparser.parse(raw)
    papers: list[Paper] = []
    for entry in parsed.entries:
        raw_id = entry.get("id") or entry.get("link", "")
        arxiv_id = normalize_arxiv_id(raw_id)
        if not arxiv_id:
            continue

        authors = [a.get("name", "") for a in entry.get("authors", []) if a.get("name")]

        categories = [t.get("term", "") for t in entry.get("tags", []) if t.get("term")]
        if not categories and entry.get("arxiv_primary_category"):
            term = entry["arxiv_primary_category"].get("term")
            if term:
                categories = [term]

        announced = _entry_date(entry) or fallback_date

        papers.append(
            Paper(
                arxiv_id=arxiv_id,
                title=_clean(entry.get("title", "")),
                authors=authors,
                abstract=_clean(entry.get("summary", "")),
                link=entry.get("link", "") or f"https://arxiv.org/abs/{arxiv_id}",
                categories=categories,
                announced_date=announced,
            )
        )
    return papers


def merge_duplicates(papers: list[Paper]) -> list[Paper]:
    """Collapse same-day cross-category duplicates by arxiv_id (pure).

    A paper can appear in several category feeds; we keep the first occurrence
    and union its categories (preserving first-seen order), so the candidate
    pool holds one entry per arxiv_id.
    """
    merged: dict[str, Paper] = {}
    for p in papers:
        existing = merged.get(p.arxiv_id)
        if existing is None:
            merged[p.arxiv_id] = p.model_copy(deep=True)
            continue
        for cat in p.categories:
            if cat not in existing.categories:
                existing.categories.append(cat)
    return list(merged.values())


def _entry_date(entry) -> str | None:
    parsed = entry.get("published_parsed") or entry.get("updated_parsed")
    if parsed:
        return time.strftime("%Y-%m-%d", parsed)
    return None


def _clean(text: str) -> str:
    """Collapse whitespace; arXiv abstracts often carry hard line breaks."""
    return " ".join(text.split())
