r"""One-time migration: flat UserProfile.keywords -> keyword_groups (S6.1).

S6.1 replaced the per-user flat keyword list with user-defined keyword GROUPS
(see src/digest/schemas.py). This converts any legacy users.jsonl line:

  - non-empty "keywords": [...]  ->  a single group {name:"默认", keywords, weight:1.0}
  - empty / missing keywords      ->  keyword_groups stays []  (=> global fallback)

It reads RAW JSON lines (not via UserProfile) because pydantic would silently
drop the now-removed "keywords" field on load, losing the data before we can
migrate it.

Idempotent: lines already on the new shape (no "keywords" key, or already
carrying keyword_groups) pass through unchanged. Safe to run repeatedly.

Run:
    .\.venv\Scripts\python.exe scripts/migrate_flat_keywords_to_groups.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))
sys.path.insert(0, str(PROJECT_ROOT))  # config package lives at project root

from config.settings import load_settings  # noqa: E402
from digest.schemas import KeywordGroup, UserProfile  # noqa: E402
from digest.users import UserStore  # noqa: E402

_DEFAULT_GROUP = "默认"


def _migrate_record(raw: dict) -> UserProfile:
    """Convert one raw users.jsonl record dict to a (new-shape) UserProfile."""
    flat = raw.pop("keywords", None)  # drop the legacy field if present
    # Only seed a group when there's no new-shape config yet and flat had data.
    if flat and not raw.get("keyword_groups"):
        raw["keyword_groups"] = [
            KeywordGroup(name=_DEFAULT_GROUP, keywords=list(flat), weight=1.0).model_dump()
        ]
    return UserProfile.model_validate(raw)


def main() -> None:
    settings = load_settings()
    path = settings.data_dir / "users.jsonl"
    if not path.exists():
        print(f"no users.jsonl at {path}; nothing to migrate")
        return

    migrated: list[UserProfile] = []
    converted = 0
    with path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            raw = json.loads(line)
            had_flat = bool(raw.get("keywords"))
            user = _migrate_record(raw)
            if had_flat:
                converted += 1
                print(f"convert {user.user_id}: {len(user.keyword_groups[0].keywords)} 关键词 -> 组 '{_DEFAULT_GROUP}'")
            migrated.append(user)

    UserStore(path).save_all(migrated)
    print(f"done: {converted} converted, {len(migrated)} total -> {path}")


if __name__ == "__main__":
    main()
