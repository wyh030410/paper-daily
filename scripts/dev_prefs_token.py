r"""Dev helper: print a preference-center link for local smoke testing (S6).

Signs a per-user token with PREF_TOKEN_SECRET and prints the /prefs and
/unsubscribe URLs you can open in a browser while `python -m web` is running.

  --enable   flip the user's self_service flag to True first (so the gated
             Web center actually lets them in), persisting via UserStore.
  --seed     create a demo user (with two keyword groups) if it doesn't exist.

Reads PREF_TOKEN_SECRET / PUBLIC_BASE_URL / PAPER_DATA_DIR from the same .env
+ env the app uses, so the token matches what the running server verifies.

Run (PowerShell, same shell where you set the env / will boot the server):
    .\.venv\Scripts\python.exe scripts/dev_prefs_token.py alice --seed --enable
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))
sys.path.insert(0, str(PROJECT_ROOT))

from config.settings import load_settings  # noqa: E402
from digest import tokens  # noqa: E402
from digest.schemas import KeywordGroup, LengthTier, UserProfile  # noqa: E402
from digest.users import UserStore  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("user_id")
    ap.add_argument("--enable", action="store_true", help="set self_service=True")
    ap.add_argument("--seed", action="store_true", help="create the user if missing")
    args = ap.parse_args()

    settings = load_settings()
    if not settings.pref_token_secret:
        sys.exit("PREF_TOKEN_SECRET 未设置（在 .env 或当前 shell 环境里配置）")
    base = settings.public_base_url or "http://127.0.0.1:8000"

    store = UserStore(settings.data_dir / "users.jsonl")
    users = store.load_all()
    user = next((u for u in users if u.user_id == args.user_id), None)

    if user is None:
        if not args.seed:
            sys.exit(f"用户 {args.user_id} 不存在（加 --seed 创建一个演示用户）")
        today = time.strftime("%Y-%m-%d")
        user = UserProfile(
            user_id=args.user_id,
            email=f"{args.user_id}@example.com",
            keyword_groups=[
                KeywordGroup(name="agent", keywords=["agent", "multi-agent"], weight=1.0),
                KeywordGroup(name="rl", keywords=["reinforcement learning", "RLHF"], weight=0.8),
            ],
            min_score=1.0,
            length=LengthTier.standard,
            self_service=args.enable,
            created_date=today,
            updated_date=today,
        )
        users.append(user)
        store.save_all(users)
        print(f"seeded demo user {args.user_id} (self_service={user.self_service})")
    elif args.enable and not user.self_service:
        user.self_service = True
        store.upsert(user)
        print(f"enabled self_service for {args.user_id}")

    if not user.self_service:
        print("⚠ 该用户 self_service=False，Web 会以 404 拒绝（加 --enable 放行）")

    token = tokens.sign(args.user_id, settings.pref_token_secret)
    print(f"\nprefs:       {base}/prefs?token={token}")
    print(f"unsubscribe: {base}/unsubscribe?token={token}")


if __name__ == "__main__":
    main()
