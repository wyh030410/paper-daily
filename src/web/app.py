"""FastAPI self-service preference center (S6).

Routes (token = signed user_id from the email footer):
  GET  /prefs?token=…        render prefilled form (read-only, never mutates)
  POST /prefs                 CSRF-checked: save keywords/length, or resubscribe
  GET  /unsubscribe?token=…   confirmation page (avoids prefetch mis-trigger)
  POST /unsubscribe           idempotent unsubscribe; also the List-Unsubscribe
                              one-click landing (no CSRF — see below)
  GET  /healthz               liveness probe

Identity comes only from the signed token; users never type their email. A
valid token for a non-whitelisted (self_service=False) user is treated exactly
like an invalid one (404) so the page neither leaks existence nor lets anyone
manage a profile that isn't gated in.
"""

from __future__ import annotations

import time

from pathlib import Path

from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from pydantic import ValidationError

from config.settings import Settings, build_user_store, load_settings
from digest import tokens
from digest.preferences import (
    MAX_GROUPS,
    MAX_KEYWORDS_PER_GROUP,
    MAX_TOTAL_KEYWORDS,
    PreferenceCommand,
    PreferenceError,
    PreferenceStore,
)
from digest.schemas import KeywordGroup, LengthTier, SortMode, UserProfile

from .security import RateLimiter, check_csrf, issue_csrf

_TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"

_LENGTH_CHOICES = [
    ("brief", "简 · 少而精"),
    ("standard", "标 · 默认"),
    ("comprehensive", "详 · 多而广"),
]

_SORT_CHOICES = [
    ("category", "按类别分组（默认）"),
    ("score", "按相关度从高到低"),
]


class _Unauthorized(Exception):
    """Token invalid / unknown user / not whitelisted — all rendered as 404."""


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or load_settings()
    if not settings.pref_token_secret:
        raise RuntimeError("PREF_TOKEN_SECRET 未配置，无法启动偏好中心")
    secret = settings.pref_token_secret

    app = FastAPI(title="论文日报 · 偏好中心", docs_url=None, redoc_url=None)
    templates = Jinja2Templates(directory=str(_TEMPLATES_DIR))
    store = PreferenceStore(build_user_store(settings))
    limiter = RateLimiter(max_hits=30, window_seconds=60.0)

    # Global keyword.yaml groups, offered as a one-click "load defaults" in the
    # editor. Per-keyword weights aren't in the per-user model, so we keep only
    # the group-level weight (group_weights > 1.0).
    defaults_json = [
        {
            "name": name,
            "weight": settings.group_weights.get(name, 1.0),
            "keywords": list(kws),
        }
        for name, kws in settings.keyword_groups.items()
    ]

    def _client_key(request: Request) -> str:
        return request.client.host if request.client else "unknown"

    def _rate_limited(request: Request) -> bool:
        return not limiter.allow(_client_key(request), time.monotonic())

    def _resolve(token: str) -> tuple[str, UserProfile]:
        """Return (token, whitelisted user) or raise _Unauthorized."""
        user_id = tokens.verify(token, secret)
        if not user_id:
            raise _Unauthorized
        try:
            user = store.get(user_id)
        except PreferenceError as exc:
            raise _Unauthorized from exc
        if not user.self_service:
            raise _Unauthorized
        return token, user

    def _error(request: Request, message: str, code: int = 404) -> HTMLResponse:
        return templates.TemplateResponse(
            request, "error.html", {"message": message}, status_code=code
        )

    def _render_prefs(
        request: Request, token: str, user: UserProfile, *, saved: bool = False
    ) -> HTMLResponse:
        return templates.TemplateResponse(
            request,
            "prefs.html",
            {
                "token": token,
                "user": user,
                "saved": saved,
                "csrf_token": issue_csrf(user.user_id, secret),
                "groups_json": [g.model_dump() for g in user.keyword_groups],
                "defaults_json": defaults_json,
                "min_score": user.min_score,
                "length_choices": _LENGTH_CHOICES,
                "sort_choices": _SORT_CHOICES,
                "max_groups": MAX_GROUPS,
                "max_keywords_per_group": MAX_KEYWORDS_PER_GROUP,
                "max_total_keywords": MAX_TOTAL_KEYWORDS,
            },
        )

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/prefs", response_class=HTMLResponse)
    def get_prefs(request: Request, token: str = "") -> HTMLResponse:
        try:
            token, user = _resolve(token)
        except _Unauthorized:
            return _error(request, "链接无效或已失效。")
        return _render_prefs(request, token, user)

    @app.post("/prefs", response_class=HTMLResponse)
    def post_prefs(
        request: Request,
        token: str = Form(""),
        csrf_token: str = Form(""),
        action: str = Form("save"),
        group_name: list[str] = Form(default=[]),
        group_weight: list[str] = Form(default=[]),
        group_keywords: list[str] = Form(default=[]),
        min_score: str = Form("1"),
        length: str = Form(""),
        sort_by: str = Form("category"),
    ) -> HTMLResponse:
        if _rate_limited(request):
            return _error(request, "请求过于频繁，请稍后再试。", code=429)
        try:
            token, user = _resolve(token)
        except _Unauthorized:
            return _error(request, "链接无效或已失效。")
        if not check_csrf(csrf_token, user.user_id, secret):
            return _error(request, "表单已过期，请刷新页面重试。", code=400)

        try:
            if action == "resubscribe":
                commands = [
                    PreferenceCommand(user_id=user.user_id, action="resubscribe")
                ]
            else:
                # Build (and thus validate, e.g. the length enum) BOTH commands
                # before mutating, so a bad input can't leave groups
                # half-applied across the two upserts.
                commands = [
                    PreferenceCommand(
                        user_id=user.user_id,
                        action="set_groups",
                        keyword_groups=_parse_group_cards(
                            group_name, group_weight, group_keywords
                        ),
                        min_score=_parse_float(min_score),
                    ),
                    PreferenceCommand(
                        user_id=user.user_id, action="set_length", length=length
                    ),
                    PreferenceCommand(
                        user_id=user.user_id, action="set_sort", sort_by=sort_by
                    ),
                ]
        except (ValidationError, ValueError):
            return _error(request, "输入无效，请检查后重试。", code=400)

        try:
            for cmd in commands:
                user = store.apply(cmd)
        except PreferenceError as exc:
            return _error(request, f"保存失败：{exc}", code=400)

        return _render_prefs(request, token, user, saved=True)

    @app.get("/unsubscribe", response_class=HTMLResponse)
    def get_unsubscribe(request: Request, token: str = "") -> HTMLResponse:
        try:
            token, user = _resolve(token)
        except _Unauthorized:
            return _error(request, "链接无效或已失效。")
        return templates.TemplateResponse(
            request,
            "unsubscribe.html",
            {
                "token": token,
                "user": user,
                "csrf_token": issue_csrf(user.user_id, secret),
            },
        )

    @app.post("/unsubscribe", response_class=HTMLResponse)
    def post_unsubscribe(request: Request, token: str = Form("")) -> HTMLResponse:
        # No CSRF token required: this is the RFC 8058 List-Unsubscribe-Post
        # one-click landing (the MUA posts without our form token). It is safe
        # because the URL carries the unguessable signed identity token and the
        # action is an idempotent, safe opt-out.
        if _rate_limited(request):
            return _error(request, "请求过于频繁，请稍后再试。", code=429)
        try:
            token, user = _resolve(token)
        except _Unauthorized:
            return _error(request, "链接无效或已失效。")
        user = store.apply(
            PreferenceCommand(user_id=user.user_id, action="unsubscribe")
        )
        return templates.TemplateResponse(
            request,
            "unsubscribe.html",
            {
                "token": token,
                "user": user,
                "csrf_token": issue_csrf(user.user_id, secret),
            },
        )

    return app


def _parse_float(raw: str) -> float:
    """Parse a numeric form field; raises ValueError on garbage (-> 400)."""
    return float(raw.strip())


def _parse_group_cards(
    names: list[str], weights: list[str], keyword_blobs: list[str]
) -> list[KeywordGroup]:
    """Assemble KeywordGroups from the editor's parallel per-card arrays.

    The three lists are positionally aligned (one entry per card). A card that
    is entirely empty (no name and no keywords) is dropped, so stray blank cards
    don't trip validation. Keyword blobs are newline-separated.
    """
    groups: list[KeywordGroup] = []
    for name, weight, blob in zip(names, weights, keyword_blobs):
        keywords = [line.strip() for line in blob.splitlines() if line.strip()]
        if not name.strip() and not keywords:
            continue
        groups.append(
            KeywordGroup(name=name, keywords=keywords, weight=_parse_float(weight))
        )
    return groups
