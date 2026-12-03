"""Assemble, compile and run the LangGraph digest pipeline.

S5 graph (per-user fan-out):
    START -> load_users -> fetch -> select_per_user
          -> summarize -> dispatch_per_user -> END

Fetch (category union) and summarize (selected-paper union) run once globally;
select + dispatch loop over users. Dependencies (source / llm / user_store /
store_factory / notifier_factory) are injectable so the graph can be exercised
in tests without network or a real LLM.
"""

from __future__ import annotations

import time

from langgraph.graph import END, START, StateGraph

from config.settings import (
    Settings,
    build_llm,
    build_store,
    build_user_notifiers,
    build_user_store,
)

from . import nodes
from .sources import RssDailySource
from .state import DigestState


def build_graph(
    settings: Settings,
    *,
    source=None,
    llm=None,
    user_store=None,
    store_factory=None,
    notifier_factory=None,
):
    source = source or RssDailySource(user_agent=settings.user_agent)
    llm = llm or build_llm(settings)
    user_store = user_store or build_user_store(settings)
    store_factory = store_factory or (lambda user_id: build_store(settings, user_id))
    notifier_factory = notifier_factory or (
        lambda user: build_user_notifiers(settings, user)
    )

    g = StateGraph(DigestState)
    g.add_node("load_users", nodes.make_load_users_node(user_store))
    g.add_node("fetch_papers", nodes.make_fetch_node(source, settings))
    g.add_node("select_per_user", nodes.make_select_node(settings, store_factory))
    g.add_node(
        "summarize_papers",
        nodes.make_summarize_node(llm, settings.summarize_concurrency),
    )
    g.add_node(
        "dispatch_per_user",
        nodes.make_dispatch_node(settings, store_factory, notifier_factory),
    )

    g.add_edge(START, "load_users")
    g.add_edge("load_users", "fetch_papers")
    g.add_edge("fetch_papers", "select_per_user")
    g.add_edge("select_per_user", "summarize_papers")
    g.add_edge("summarize_papers", "dispatch_per_user")
    g.add_edge("dispatch_per_user", END)

    return g.compile()


def run(settings: Settings, run_date: str | None = None) -> DigestState:
    """Run the pipeline once. run_date anchors to arXiv announcement day;
    defaults to local date when not provided."""
    run_date = run_date or time.strftime("%Y-%m-%d")
    app = build_graph(settings)
    return app.invoke({"run_date": run_date})
