"""Shared Pydantic data models (see tasks/00-overview.md §4)."""

from __future__ import annotations

import re
from enum import Enum

from pydantic import BaseModel, Field

_VERSION_SUFFIX = re.compile(r"v\d+$")


def normalize_arxiv_id(raw: str) -> str:
    """Strip URL prefix and trailing version (vN) to get a stable dedup key.

    Examples
    --------
    >>> normalize_arxiv_id("http://arxiv.org/abs/2401.12345v2")
    '2401.12345'
    >>> normalize_arxiv_id("oai:arXiv.org:2401.12345")
    '2401.12345'
    """
    ident = raw.strip()
    # Drop any URL / OAI prefix, keep the last path-ish segment.
    ident = ident.rsplit("/", 1)[-1]
    ident = ident.rsplit(":", 1)[-1]
    ident = _VERSION_SUFFIX.sub("", ident)
    return ident


class Paper(BaseModel):
    """A single arXiv candidate paper (from a PaperSource)."""

    arxiv_id: str  # normalized (no version suffix) — used as dedup key
    title: str
    authors: list[str] = Field(default_factory=list)
    abstract: str
    link: str
    categories: list[str] = Field(default_factory=list)
    announced_date: str  # arXiv announcement day (YYYY-MM-DD), not local date


class PaperSummary(BaseModel):
    """LLM-extracted core contribution for one paper."""

    arxiv_id: str
    title: str
    link: str
    categories: list[str] = Field(default_factory=list)
    core_contribution: str  # 1–3 句中文核心贡献


class LengthTier(str, Enum):
    """日报长度偏好 → top_n（映射写在 config/settings.py，可调）。"""

    brief = "brief"                  # 简：少而精
    standard = "standard"            # 标：默认
    comprehensive = "comprehensive"  # 详：多而广


class SortMode(str, Enum):
    """日报内文章排序方式（S6.x）。两种模式都会展示分数与命中词语。"""

    category = "category"  # 按主类别分组（默认，保持历史行为）
    score = "score"        # 按相关度（加权分）从高到低


class KeywordGroup(BaseModel):
    """用户自定义的一组关键词（S6.1）。

    组名只是单纯标记，用于规整整理；权重落到组级（无关键词级权重）。
    """

    name: str
    keywords: list[str] = Field(default_factory=list)
    weight: float = 1.0


class UserProfile(BaseModel):
    """Per-user 个性化配置（S5）。空/None 字段回退全局模板。

    See tasks/00-overview.md §4.1. This is also the S6 self-service base.
    """

    user_id: str                          # 稳定主键（slug/uuid）
    email: str | None = None              # 邮件渠道地址
    ilink_user_id: str | None = None      # 微信渠道
    # S6.1: 关键词改为用户自定义"组别"（取代旧的扁平 keywords）。
    # 空 => 回退全局 keywords.yaml 模板。
    keyword_groups: list[KeywordGroup] = Field(default_factory=list)
    min_score: float = 1.0                # 每用户加权分阈值
    categories: list[str] | None = None   # None => 回退全局 categories.yaml
    length: LengthTier = LengthTier.standard
    sort_by: SortMode = SortMode.category  # 日报排序方式（空/旧档回退 category）
    status: str = "active"                # "active" | "unsubscribed"
    self_service: bool = False            # S6 灰度准入闸：True 才放行 Web 偏好中心
    created_date: str
    updated_date: str


class PreferenceCommand(BaseModel):
    """渠道无关的偏好变更指令（see tasks/00-overview.md §4.2）。

    Web 表单、未来的对话式 / CLI 前端都组装它并交给 PreferenceStore.apply。
    """

    user_id: str
    action: str  # set_groups | set_length | set_sort | unsubscribe | resubscribe
    keyword_groups: list[KeywordGroup] | None = None
    min_score: float | None = None
    length: LengthTier | None = None
    sort_by: SortMode | None = None
