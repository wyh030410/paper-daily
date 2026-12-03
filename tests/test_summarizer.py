"""Unit tests for concurrent summarization (no network / no real LLM).

Fakes ``llm.with_structured_output(...)`` with a ``RunnableLambda`` so the
real ``prompt | structured`` chain (and its ``.batch`` path) is exercised.
"""

import time
from types import SimpleNamespace

from langchain_core.runnables import RunnableLambda

from digest.schemas import Paper
from digest.summarizer import summarize_papers


class FakeLLM:
    """Stand-in LLM whose structured-output runnable is ``RunnableLambda(fn)``.

    ``fn`` receives the formatted prompt value; raising from it simulates a
    per-paper extraction failure.
    """

    def __init__(self, fn):
        self._fn = fn

    def with_structured_output(self, _schema):
        return RunnableLambda(self._fn)


def _paper(pid: str, title: str) -> Paper:
    return Paper(
        arxiv_id=pid,
        title=title,
        abstract=f"abstract of {title}",
        link=f"https://arxiv.org/abs/{pid}",
        categories=["cs.AI"],
        announced_date="2026-06-15",
    )


def _ok(_prompt_value):
    return SimpleNamespace(core_contribution="  贡献  ")


def test_preserves_input_order():
    papers = [_paper(str(i), f"paper {i}") for i in range(6)]
    out = summarize_papers(papers, FakeLLM(_ok))
    assert [s.arxiv_id for s in out] == [p.arxiv_id for p in papers]


def test_contribution_is_stripped():
    out = summarize_papers([_paper("1", "p")], FakeLLM(_ok))
    assert out[0].core_contribution == "贡献"


def test_single_failure_is_isolated():
    def fn(prompt_value):
        if "BOOM" in prompt_value.to_string():
            raise RuntimeError("simulated extraction failure")
        return SimpleNamespace(core_contribution="贡献")

    papers = [_paper("a", "fine one"), _paper("b", "BOOM paper"), _paper("c", "also fine")]
    out = summarize_papers(papers, FakeLLM(fn))

    by_id = {s.arxiv_id: s.core_contribution for s in out}
    assert by_id["a"] == "贡献"
    assert by_id["b"] == "（核心贡献抽取失败）"
    assert by_id["c"] == "贡献"


def test_empty_papers_returns_empty():
    assert summarize_papers([], FakeLLM(_ok)) == []


def test_runs_concurrently():
    """5 papers each 'taking' 50ms run well under the 250ms serial cost."""
    def slow(_prompt_value):
        time.sleep(0.05)
        return SimpleNamespace(core_contribution="贡献")

    papers = [_paper(str(i), f"p{i}") for i in range(5)]
    start = time.perf_counter()
    out = summarize_papers(papers, FakeLLM(slow), max_concurrency=5)
    elapsed = time.perf_counter() - start

    assert len(out) == 5
    assert elapsed < 0.2  # generous margin; serial would be ~0.25s
