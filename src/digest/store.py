"""JSONL persistence: seen-id dedup set + daily core-contribution archive.

MVP storage (see tasks/00-overview.md §2): we only persist
  1. the set of already-processed arxiv_ids (dedup key), and
  2. one archive file per announcement day holding the PaperSummary list.
No PDFs / full text / vector store.

Single-process, run-once-and-exit: the seen set is loaded into memory at
startup and appended to on disk; concurrent writes are not a concern.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

from .schemas import PaperSummary, normalize_arxiv_id

logger = logging.getLogger(__name__)


class Store:
    """File-backed seen-id set + per-day summary archive (JSONL)."""

    def __init__(self, seen_path: Path, archive_dir: Path) -> None:
        self._seen_path = Path(seen_path)
        self._archive_dir = Path(archive_dir)
        self._seen: set[str] = self._load_seen()

    def _load_seen(self) -> set[str]:
        seen: set[str] = set()
        if not self._seen_path.exists():
            return seen
        with self._seen_path.open("r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    arxiv_id = json.loads(line).get("arxiv_id")
                except (json.JSONDecodeError, AttributeError):
                    logger.warning("store: 跳过 seen 文件坏行: %s", line)
                    continue
                if arxiv_id:
                    seen.add(normalize_arxiv_id(arxiv_id))
        logger.info("store: 载入 %d 个 seen-id", len(seen))
        return seen

    def is_seen(self, arxiv_id: str) -> bool:
        return normalize_arxiv_id(arxiv_id) in self._seen

    def mark_seen(self, arxiv_ids: list[str]) -> None:
        """Append newly-seen ids to disk + memory; skip ones already known."""
        new_ids = []
        for raw in arxiv_ids:
            norm = normalize_arxiv_id(raw)
            if norm and norm not in self._seen:
                self._seen.add(norm)
                new_ids.append(norm)
        if not new_ids:
            return
        self._seen_path.parent.mkdir(parents=True, exist_ok=True)
        with self._seen_path.open("a", encoding="utf-8") as f:
            for norm in new_ids:
                f.write(json.dumps({"arxiv_id": norm}, ensure_ascii=False) + "\n")
        logger.info("store: 新标记 %d 个 seen-id", len(new_ids))

    def archive_summaries(self, summaries: list[PaperSummary], run_date: str) -> None:
        """Append the day's PaperSummary list to archive/{run_date}.jsonl."""
        if not summaries:
            return
        self._archive_dir.mkdir(parents=True, exist_ok=True)
        path = self._archive_dir / f"{run_date}.jsonl"
        with path.open("a", encoding="utf-8") as f:
            for s in summaries:
                f.write(s.model_dump_json() + "\n")
        logger.info("store: 归档 %d 篇到 %s", len(summaries), path.name)
