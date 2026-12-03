r"""One-time migration: config/recipients.yaml -> data/users.jsonl (S5).

Each broadcast recipient becomes a UserProfile with:
  - user_id  = email local-part slug (collisions get a -2 / -3 suffix)
  - email    = the address
  - keywords = []   (=> falls back to global keywords.yaml template)
  - categories = None (=> falls back to global categories.yaml)
  - length   = standard

To avoid re-delivering already-seen papers on the first personalized run, the
existing global data/seen.jsonl is copied into each new user's
data/users/<user_id>/seen.jsonl.

Idempotent: existing users (by user_id) are kept; only new emails are added.

Run:
    .\.venv\Scripts\python.exe scripts/migrate_recipients_to_users.py
"""

from __future__ import annotations

import re
import shutil
import sys
import time
from pathlib import Path

import yaml

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))
sys.path.insert(0, str(PROJECT_ROOT))  # config package lives at project root

from config.settings import load_settings  # noqa: E402
from digest.schemas import LengthTier, UserProfile  # noqa: E402
from digest.users import UserStore  # noqa: E402


def slugify_email(email: str) -> str:
    local = email.split("@", 1)[0].lower()
    slug = re.sub(r"[^a-z0-9]+", "-", local).strip("-")
    return slug or "user"


def unique_slug(base: str, taken: set[str]) -> str:
    if base not in taken:
        return base
    i = 2
    while f"{base}-{i}" in taken:
        i += 1
    return f"{base}-{i}"


def main() -> None:
    settings = load_settings()
    recipients_path = PROJECT_ROOT / "config" / "recipients.yaml"
    if not recipients_path.exists():
        print(f"no recipients.yaml at {recipients_path}; nothing to migrate")
        return

    with recipients_path.open("r", encoding="utf-8") as f:
        emails = (yaml.safe_load(f) or {}).get("recipients", []) or []

    user_store = UserStore(settings.data_dir / "users.jsonl")
    existing = user_store.load_all()
    by_email = {u.email: u for u in existing if u.email}
    taken = {u.user_id for u in existing}

    today = time.strftime("%Y-%m-%d")
    global_seen = settings.data_dir / "seen.jsonl"

    added = 0
    for email in emails:
        if email in by_email:
            print(f"skip {email}: already migrated as '{by_email[email].user_id}'")
            continue
        uid = unique_slug(slugify_email(email), taken)
        taken.add(uid)
        existing.append(
            UserProfile(
                user_id=uid,
                email=email,
                keywords=[],
                categories=None,
                length=LengthTier.standard,
                status="active",
                created_date=today,
                updated_date=today,
            )
        )
        # Inherit the global seen set so the first personalized run is quiet.
        user_seen = settings.data_dir / "users" / uid / "seen.jsonl"
        if global_seen.exists():
            user_seen.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(global_seen, user_seen)
            print(f"add {email} -> {uid} (inherited global seen)")
        else:
            print(f"add {email} -> {uid} (no global seen to inherit)")
        added += 1

    user_store.save_all(existing)
    print(f"done: {added} new user(s), {len(existing)} total -> {user_store._path}")


if __name__ == "__main__":
    main()
