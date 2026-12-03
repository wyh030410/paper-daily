"""LLM core-contribution extraction (DeepSeek).

Input is only the abstract (no PDF). Output is constrained to PaperSummary
via structured output; core_contribution is 1–3 Chinese sentences.

S4.2: per-paper extraction runs concurrently via ``chain.batch`` (bounded by
``max_concurrency``). ``return_exceptions=True`` isolates a single failure so
it does not drag down the batch, and ``batch`` preserves input order so the
report keeps the filter's score-desc ordering.
"""

from __future__ import annotations

import logging

from langchain_core.prompts import ChatPromptTemplate
from pydantic import BaseModel, Field

from .schemas import Paper, PaperSummary

logger = logging.getLogger(__name__)

_SYSTEM = (
    "你是论文速读助手。给定一篇论文的标题与摘要，用 1-3 句简体中文概括它的"
    "核心贡献：做了什么、相比已有工作的关键改进。只依据摘要，不要臆测、不要"
    "编造摘要中没有的结果。直接给贡献，不要寒暄、不要复述标题。"
)

_HUMAN = "标题：{title}\n\n摘要：{abstract}"


class _Contribution(BaseModel):
    """LLM structured-output target (just the free-text contribution)."""

    core_contribution: str = Field(description="1-3 句中文核心贡献")


def summarize_papers(
    papers: list[Paper],
    llm,
    *,
    max_concurrency: int = 8,
) -> list[PaperSummary]:
    """Extract core contributions for each paper, concurrently.

    Calls the LLM for all papers via ``chain.batch`` bounded by
    ``max_concurrency``. Order is preserved (batch returns in input order) and
    a single paper's failure is isolated (``return_exceptions=True``), falling
    back to a placeholder contribution.
    """
    prompt = ChatPromptTemplate.from_messages(
        [("system", _SYSTEM), ("human", _HUMAN)]
    )
    chain = prompt | llm.with_structured_output(_Contribution)

    inputs = [{"title": p.title, "abstract": p.abstract} for p in papers]
    results = chain.batch(
        inputs,
        config={"max_concurrency": max_concurrency},
        return_exceptions=True,
    )

    summaries: list[PaperSummary] = []
    for paper, result in zip(papers, results):
        if isinstance(result, Exception):  # isolate a single failure
            logger.warning("抽取失败 %s: %s", paper.arxiv_id, result)
            contribution = "（核心贡献抽取失败）"
        else:
            contribution = result.core_contribution.strip()

        summaries.append(
            PaperSummary(
                arxiv_id=paper.arxiv_id,
                title=paper.title,
                link=paper.link,
                categories=paper.categories,
                core_contribution=contribution,
            )
        )
    return summaries
