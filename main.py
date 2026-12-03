"""Entry point: run the digest pipeline once.

Usage:
    python main.py            # use today's local date as run_date
    python main.py 2026-06-15 # explicit arXiv announcement day
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path

# Make `src/` and project root importable when run as a plain script.
ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

# The digest is Chinese; force UTF-8 on stdout *and* stderr so it prints on
# cp936 consoles (Windows) and C-locale cron shells (Linux). logging writes to
# stderr, so that stream matters for the per-day deploy logs too.
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8")

from config.settings import load_settings  # noqa: E402
from digest.graph import run  # noqa: E402


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    run_date = sys.argv[1] if len(sys.argv) > 1 else None
    try:
        settings = load_settings()
        run(settings, run_date=run_date)
    except Exception:
        # Top-level guard: log the full traceback (timestamped, into the
        # per-day deploy log) and exit non-zero so cron can flag the failure.
        # Per-channel delivery errors are already isolated in the deliver
        # node; this catches anything earlier (network/feed/LLM/config).
        # The process still exits cleanly, so tomorrow's run is unaffected.
        logging.getLogger("paper_daily").exception("digest run failed")
        sys.exit(1)


if __name__ == "__main__":
    main()
