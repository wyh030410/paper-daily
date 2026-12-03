"""Run the preference center: `python -m web` (uvicorn on localhost).

Binds 127.0.0.1 only — Caddy reverse-proxies TLS on 443 (see deploy/). Single
worker is plenty for this low-traffic form app and keeps the in-memory rate
limiter / CSRF state coherent.
"""

from __future__ import annotations

import os

import uvicorn

from .app import create_app

app = create_app()


def main() -> None:
    host = os.getenv("PREFS_WEB_HOST", "127.0.0.1")
    port = int(os.getenv("PREFS_WEB_PORT", "8000"))
    uvicorn.run(app, host=host, port=port, log_level="info")


if __name__ == "__main__":
    main()
