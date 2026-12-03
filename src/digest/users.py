"""User profile store: data/users.jsonl (one UserProfile per line).

S5 only reads active users from the cron run, but the concurrency story is a
hard S6 requirement: a persistent Web preference center will write this file
while the daily cron reads it. So from day one we use an advisory file lock
(portalocker, cross-platform) plus atomic rewrite (temp file + os.replace) to
avoid torn reads/writes. See tasks/06-S5 §1 and tasks/07-S6.
"""

from __future__ import annotations

import logging
import os
from contextlib import contextmanager
from pathlib import Path

import portalocker

from .schemas import UserProfile

logger = logging.getLogger(__name__)


class UserStore:
    """File-backed list of UserProfile (JSONL) with locked atomic rewrite.

    Concurrency uses a sidecar lock file (users.jsonl.lock) rather than locking
    the data file itself: holding the data file open would block the atomic
    os.replace() on Windows. Readers take a shared lock; writers take an
    exclusive lock, then write a temp file and os.replace() it into place so a
    concurrent reader never sees a half-written file.
    """

    def __init__(self, path: Path) -> None:
        self._path = Path(path)
        self._lock_path = self._path.with_suffix(self._path.suffix + ".lock")

    @contextmanager
    def _lock(self, flags: int):
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with self._lock_path.open("a", encoding="utf-8") as handle:
            portalocker.lock(handle, flags)
            try:
                yield
            finally:
                portalocker.unlock(handle)

    def load_all(self) -> list[UserProfile]:
        """Read every profile under a shared lock. Bad lines are skipped."""
        if not self._path.exists():
            return []
        users: list[UserProfile] = []
        with self._lock(portalocker.LOCK_SH):
            with self._path.open("r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        users.append(UserProfile.model_validate_json(line))
                    except ValueError:
                        logger.warning("users: 跳过 users.jsonl 坏行: %s", line)
        logger.info("users: 载入 %d 个用户", len(users))
        return users

    def load_active(self) -> list[UserProfile]:
        """Profiles with status == 'active'."""
        return [u for u in self.load_all() if u.status == "active"]

    def save_all(self, users: list[UserProfile]) -> None:
        """Atomically rewrite the whole file under an exclusive lock."""
        tmp_path = self._path.with_suffix(self._path.suffix + ".tmp")
        with self._lock(portalocker.LOCK_EX):
            with tmp_path.open("w", encoding="utf-8") as tmp:
                for u in users:
                    tmp.write(u.model_dump_json() + "\n")
            os.replace(tmp_path, self._path)
        logger.info("users: 原子写入 %d 个用户 → %s", len(users), self._path.name)

    def upsert(self, user: UserProfile) -> None:
        """Insert or replace one profile by user_id (load → modify → save)."""
        users = self.load_all()
        replaced = False
        for i, existing in enumerate(users):
            if existing.user_id == user.user_id:
                users[i] = user
                replaced = True
                break
        if not replaced:
            users.append(user)
        self.save_all(users)
