"""S6 self-service preference center (FastAPI).

Intentionally light: this package must NOT import LangChain / LangGraph (the
daily cron's heavy deps). It only touches digest.{schemas,users,tokens,
preferences} and config.settings. See tasks/07-S6 §实施提示.
"""
