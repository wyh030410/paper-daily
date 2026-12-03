"""Channel-agnostic preference mutation core (S6).

`PreferenceStore.apply` is the single place that validates a PreferenceCommand,
mutates the user's profile, and persists it via UserStore (which already does a
locked atomic rewrite). The Web form is just one frontend; a future
conversational / CLI frontend reuses the exact same function (see
tasks/07-S6 §3, §70).
"""

from __future__ import annotations

from datetime import date

from .schemas import (
    KeywordGroup,
    LengthTier,
    PreferenceCommand,
    SortMode,
    UserProfile,
)
from .users import UserStore

# Validation bounds for user-supplied keyword groups (S6.1).
MAX_GROUPS = 10
MAX_KEYWORDS_PER_GROUP = 20
MAX_TOTAL_KEYWORDS = 50
MAX_KEYWORD_LEN = 64
MAX_GROUP_NAME_LEN = 32
MIN_WEIGHT, MAX_WEIGHT = 0.0, 10.0

_VALID_ACTIONS = {
    "set_groups",
    "set_length",
    "set_sort",
    "unsubscribe",
    "resubscribe",
}


class PreferenceError(ValueError):
    """Domain error: invalid command or unknown user (safe to show to user)."""


class UnknownUserError(PreferenceError):
    """The command's user_id has no matching profile."""


class PreferenceStore:
    """Apply preference changes against the shared users.jsonl via UserStore."""

    def __init__(self, user_store: UserStore) -> None:
        self._users = user_store

    def get(self, user_id: str) -> UserProfile:
        """Load one profile by id, or raise UnknownUserError."""
        for u in self._users.load_all():
            if u.user_id == user_id:
                return u
        raise UnknownUserError("用户不存在")

    def apply(self, cmd: PreferenceCommand, *, today: str | None = None) -> UserProfile:
        """Validate, mutate, persist. Returns the updated profile.

        先落盘后回显：only a successful return means the change is durable.
        """
        if cmd.action not in _VALID_ACTIONS:
            raise PreferenceError(f"未知操作：{cmd.action}")

        user = self.get(cmd.user_id)

        if cmd.action == "set_groups":
            user.keyword_groups = _validate_groups(cmd.keyword_groups)
            user.min_score = _validate_min_score(cmd.min_score)
        elif cmd.action == "set_length":
            user.length = _validate_length(cmd.length)
        elif cmd.action == "set_sort":
            user.sort_by = _validate_sort(cmd.sort_by)
        elif cmd.action == "unsubscribe":
            user.status = "unsubscribed"
        elif cmd.action == "resubscribe":
            user.status = "active"

        user.updated_date = today or date.today().isoformat()
        self._users.upsert(user)
        return user


def _validate_groups(groups: list[KeywordGroup] | None) -> list[KeywordGroup]:
    if groups is None:
        raise PreferenceError("缺少关键词组别")
    if len(groups) > MAX_GROUPS:
        raise PreferenceError(f"组别最多 {MAX_GROUPS} 个")
    cleaned: list[KeywordGroup] = []
    total = 0
    for g in groups:
        name = g.name.strip()
        if not name:
            raise PreferenceError("组名不能为空")
        if len(name) > MAX_GROUP_NAME_LEN:
            raise PreferenceError(f"组名不得超过 {MAX_GROUP_NAME_LEN} 字符")
        if not (MIN_WEIGHT <= g.weight <= MAX_WEIGHT):
            raise PreferenceError(f"权重须在 [{MIN_WEIGHT}, {MAX_WEIGHT}] 之间")
        kws = [k.strip() for k in g.keywords if k and k.strip()]
        if len(kws) > MAX_KEYWORDS_PER_GROUP:
            raise PreferenceError(f"单组关键词最多 {MAX_KEYWORDS_PER_GROUP} 条")
        for k in kws:
            if len(k) > MAX_KEYWORD_LEN:
                raise PreferenceError(f"单条关键词不得超过 {MAX_KEYWORD_LEN} 字符")
        total += len(kws)
        cleaned.append(KeywordGroup(name=name, keywords=kws, weight=g.weight))
    if total > MAX_TOTAL_KEYWORDS:
        raise PreferenceError(f"关键词总数最多 {MAX_TOTAL_KEYWORDS} 条")
    return cleaned


def _validate_min_score(min_score: float | None) -> float:
    if min_score is None:
        return 1.0
    if min_score < 0:
        raise PreferenceError("min_score 不能为负")
    return min_score


def _validate_length(length: LengthTier | str | None) -> LengthTier:
    if length is None:
        raise PreferenceError("缺少长度档位")
    try:
        return LengthTier(getattr(length, "value", length))
    except ValueError:
        raise PreferenceError(f"非法长度档位：{length}") from None


def _validate_sort(sort_by: SortMode | str | None) -> SortMode:
    if sort_by is None:
        return SortMode.category
    try:
        return SortMode(getattr(sort_by, "value", sort_by))
    except ValueError:
        raise PreferenceError(f"非法排序方式：{sort_by}") from None
