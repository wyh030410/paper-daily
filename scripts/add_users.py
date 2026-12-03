r"""Admin onboarding: seed data/users.jsonl from config/onboarding.yaml.

Turns a small, human-friendly YAML list of friends (email + per-person keyword
groups + length tier) into UserProfile rows, written through UserStore so the
locked atomic rewrite is honoured even while the S6 web service is running.

This is the personalized counterpart to scripts/migrate_recipients_to_users.py:
that one bootstraps emails with EMPTY keywords (global fallback); this one sets
each friend's own keyword groups / weights / length up front.

New friends start with an empty seen set on purpose — the pipeline only fetches
the current announcement day's RSS, so they begin receiving from their join day
without being spammed with history (no global-seen inheritance needed).

Validation reuses digest.preferences (MAX_GROUPS / per-group / total / weight /
length), so this never writes a profile the web preference center would reject.

Input format (config/onboarding.yaml — see config/onboarding.example.yaml):

    users:
      - email: alice@example.com
        length: standard          # brief | standard | comprehensive (default standard)
        min_score: 1.0            # default 1.0
        sort_by: category         # category | score (default category)
        self_service: false       # default false (true => web center lets them in)
        ilink_user_id: null       # optional WeChat ilink target
        groups:                   # omit / leave empty => fall back to global keywords.yaml
          agent: [agent, multi-agent, tool use]          # shorthand: weight defaults to 1.0
          harness:                                        # full form: explicit weight
            weight: 0.5
            keywords: [evaluation harness, scaffolding]

Run (PowerShell):
    .\.venv\Scripts\python.exe scripts/add_users.py
    .\.venv\Scripts\python.exe scripts/add_users.py path\to\onboarding.yaml
    .\.venv\Scripts\python.exe scripts/add_users.py --dry-run     # validate only, no write
    .\.venv\Scripts\python.exe scripts/add_users.py --force       # overwrite existing emails

Idempotent: an email already present is skipped (keeps any prefs the user has
since changed via the web center) unless --force is given.
"""

from __future__ import annotations

import argparse
import re
import sys
import time
from pathlib import Path

import yaml

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))
sys.path.insert(0, str(PROJECT_ROOT))  # config package lives at project root

from config.settings import build_user_store, load_settings  # noqa: E402
from digest.preferences import (  # noqa: E402
    PreferenceError,
    _validate_groups,
    _validate_length,
    _validate_min_score,
    _validate_sort,
)
from digest.schemas import KeywordGroup, UserProfile  # noqa: E402

DEFAULT_ONBOARDING = PROJECT_ROOT / "config" / "onboarding.yaml"


def slugify_email(email: str) -> str:
    """email local-part -> a-z0-9 slug (matches migrate_recipients_to_users)."""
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


def coerce_groups(raw_groups) -> list[KeywordGroup]:
    """Accept the mapping form {name: [kw...]} or {name: {weight, keywords}}.

    Also tolerates a list of {name, weight, keywords} dicts. Returns raw
    KeywordGroups; bounds are enforced afterwards by _validate_groups so the
    error messages match the web center exactly.
    """
    if not raw_groups:
        return []

    items: list[tuple[str, object]]
    if isinstance(raw_groups, dict):
        items = list(raw_groups.items())
    elif isinstance(raw_groups, list):
        items = [(g.get("name", ""), g) for g in raw_groups]
    else:
        raise ValueError(f"groups 必须是映射或列表，得到 {type(raw_groups).__name__}")

    groups: list[KeywordGroup] = []
    for name, spec in items:
        if isinstance(spec, dict):
            keywords = spec.get("keywords", []) or []
            weight = float(spec.get("weight", 1.0))
        elif isinstance(spec, (list, tuple)):
            keywords = list(spec)
            weight = 1.0
        else:
            raise ValueError(f"组 '{name}' 的内容应是关键词列表或 {{weight, keywords}}")
        groups.append(KeywordGroup(name=str(name), keywords=list(keywords), weight=weight))
    return groups


def build_profile(entry: dict, *, user_id: str, today: str) -> UserProfile:
    """Validate one onboarding entry into a persistable UserProfile.

    Raises PreferenceError/ValueError on any rule the web center would reject.
    """
    groups = _validate_groups(coerce_groups(entry.get("groups")))
    min_score = _validate_min_score(entry.get("min_score"))
    length = _validate_length(entry.get("length") or "standard")
    sort_by = _validate_sort(entry.get("sort_by") or "category")
    return UserProfile(
        user_id=user_id,
        email=entry["email"],
        ilink_user_id=entry.get("ilink_user_id"),
        keyword_groups=groups,
        min_score=min_score,
        categories=entry.get("categories"),  # None => global categories.yaml
        length=length,
        sort_by=sort_by,
        status="active",
        self_service=bool(entry.get("self_service", False)),
        created_date=today,
        updated_date=today,
    )


def main() -> None:
    ap = argparse.ArgumentParser(description="Seed users.jsonl from an onboarding YAML.")
    ap.add_argument(
        "config_path",
        nargs="?",
        default=str(DEFAULT_ONBOARDING),
        help=f"onboarding YAML (default: {DEFAULT_ONBOARDING})",
    )
    ap.add_argument("--force", action="store_true", help="overwrite users whose email already exists")
    ap.add_argument("--dry-run", action="store_true", help="validate and report, but do not write")
    args = ap.parse_args()

    config_path = Path(args.config_path)
    if not config_path.exists():
        sys.exit(
            f"找不到 onboarding 文件：{config_path}\n"
            f"（从 config/onboarding.example.yaml 复制一份并填入朋友邮箱）"
        )

    with config_path.open("r", encoding="utf-8") as f:
        entries = (yaml.safe_load(f) or {}).get("users", []) or []
    if not entries:
        print(f"{config_path} 里没有 users，无事可做")
        return

    settings = load_settings()
    store = build_user_store(settings)
    existing = store.load_all()
    by_email = {u.email: u for u in existing if u.email}
    taken = {u.user_id for u in existing}

    today = time.strftime("%Y-%m-%d")

    # Pass 1: validate everything before writing anything, so a single bad
    # entry can't leave the batch half-applied.
    planned: list[tuple[str, UserProfile]] = []  # (action, profile)
    errors: list[str] = []
    for i, entry in enumerate(entries):
        email = (entry.get("email") or "").strip()
        if not email:
            errors.append(f"第 {i + 1} 个用户缺少 email")
            continue

        existing_user = by_email.get(email)
        if existing_user and not args.force:
            print(f"skip {email}：已存在为 '{existing_user.user_id}'（--force 可覆盖）")
            continue

        try:
            if existing_user:  # --force: keep the stable user_id, overwrite the rest
                profile = build_profile(entry, user_id=existing_user.user_id, today=today)
                # Preserve the original created_date when overwriting.
                profile.created_date = existing_user.created_date
                planned.append(("overwrite", profile))
            else:
                uid = unique_slug(slugify_email(email), taken)
                taken.add(uid)
                planned.append(("add", build_profile(entry, user_id=uid, today=today)))
        except (PreferenceError, ValueError, KeyError) as exc:
            errors.append(f"{email}: {exc}")

    if errors:
        print("\n校验失败，未写入任何用户：", file=sys.stderr)
        for e in errors:
            print(f"  - {e}", file=sys.stderr)
        sys.exit(1)

    if not planned:
        print("没有需要新增/覆盖的用户。")
        return

    for action, profile in planned:
        ng = len(profile.keyword_groups)
        nk = sum(len(g.keywords) for g in profile.keyword_groups)
        kw_desc = f"{ng} 组 / {nk} 词" if ng else "全局回退"
        print(f"{action:9} {profile.email} -> {profile.user_id} ({kw_desc}, {profile.length.value})")

    if args.dry_run:
        print(f"\n[dry-run] 通过校验：{len(planned)} 个用户，未写入。")
        return

    # Pass 2: persist via UserStore.upsert (locked atomic rewrite, web-safe).
    for _, profile in planned:
        store.upsert(profile)

    print(f"\n完成：写入 {len(planned)} 个用户 → {store._path}")


if __name__ == "__main__":
    main()
