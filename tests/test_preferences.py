"""PreferenceStore.apply: group validation, status changes, persistence (S6.1)."""

import pytest

from digest.preferences import (
    MAX_GROUPS,
    MAX_KEYWORDS_PER_GROUP,
    MAX_TOTAL_KEYWORDS,
    PreferenceError,
    PreferenceStore,
    UnknownUserError,
)
from digest.schemas import (
    KeywordGroup,
    LengthTier,
    PreferenceCommand,
    SortMode,
    UserProfile,
)
from digest.users import UserStore


def _seed(tmp_path):
    store = UserStore(tmp_path / "users.jsonl")
    store.save_all([
        UserProfile(
            user_id="alice",
            email="alice@example.com",
            keyword_groups=[KeywordGroup(name="agent", keywords=["agent"], weight=1.0)],
            min_score=1.0,
            length=LengthTier.standard,
            self_service=True,
            created_date="2026-06-01",
            updated_date="2026-06-01",
        )
    ])
    return store


def _set_groups(groups, *, min_score=1.0):
    return PreferenceCommand(
        user_id="alice", action="set_groups", keyword_groups=groups, min_score=min_score
    )


def test_set_groups_persists_and_bumps_date(tmp_path):
    store = _seed(tmp_path)
    prefs = PreferenceStore(store)
    prefs.apply(
        _set_groups(
            [KeywordGroup(name="rl", keywords=["RLHF", " PPO "], weight=0.8)],
            min_score=0.5,
        ),
        today="2026-06-16",
    )
    reloaded = {u.user_id: u for u in UserStore(tmp_path / "users.jsonl").load_all()}["alice"]
    assert reloaded.keyword_groups[0].name == "rl"
    assert reloaded.keyword_groups[0].keywords == ["RLHF", "PPO"]  # trimmed
    assert reloaded.keyword_groups[0].weight == 0.8
    assert reloaded.min_score == 0.5
    assert reloaded.updated_date == "2026-06-16"


def test_too_many_groups_rejected(tmp_path):
    prefs = PreferenceStore(_seed(tmp_path))
    groups = [KeywordGroup(name=f"g{i}", keywords=["k"]) for i in range(MAX_GROUPS + 1)]
    with pytest.raises(PreferenceError):
        prefs.apply(_set_groups(groups))


def test_too_many_keywords_in_group_rejected(tmp_path):
    prefs = PreferenceStore(_seed(tmp_path))
    big = KeywordGroup(name="g", keywords=[f"k{i}" for i in range(MAX_KEYWORDS_PER_GROUP + 1)])
    with pytest.raises(PreferenceError):
        prefs.apply(_set_groups([big]))


def test_total_keywords_cap_rejected(tmp_path):
    prefs = PreferenceStore(_seed(tmp_path))
    # Spread across groups to exceed the total while staying under per-group cap.
    groups = [
        KeywordGroup(name=f"g{i}", keywords=[f"k{i}-{j}" for j in range(20)])
        for i in range(3)
    ]  # 60 > MAX_TOTAL_KEYWORDS (50)
    assert sum(len(g.keywords) for g in groups) > MAX_TOTAL_KEYWORDS
    with pytest.raises(PreferenceError):
        prefs.apply(_set_groups(groups))


def test_empty_group_name_rejected(tmp_path):
    prefs = PreferenceStore(_seed(tmp_path))
    with pytest.raises(PreferenceError):
        prefs.apply(_set_groups([KeywordGroup(name="   ", keywords=["k"])]))


def test_weight_out_of_range_rejected(tmp_path):
    prefs = PreferenceStore(_seed(tmp_path))
    with pytest.raises(PreferenceError):
        prefs.apply(_set_groups([KeywordGroup(name="g", keywords=["k"], weight=99.0)]))


def test_negative_min_score_rejected(tmp_path):
    prefs = PreferenceStore(_seed(tmp_path))
    with pytest.raises(PreferenceError):
        prefs.apply(_set_groups([KeywordGroup(name="g", keywords=["k"])], min_score=-1.0))


def test_set_length_applies_valid_tier(tmp_path):
    prefs = PreferenceStore(_seed(tmp_path))
    prefs.apply(PreferenceCommand(user_id="alice", action="set_length",
                                  length="comprehensive"))
    assert prefs.get("alice").length == LengthTier.comprehensive


def test_default_sort_is_category(tmp_path):
    prefs = PreferenceStore(_seed(tmp_path))
    assert prefs.get("alice").sort_by == SortMode.category


def test_set_sort_applies_valid_mode(tmp_path):
    prefs = PreferenceStore(_seed(tmp_path))
    prefs.apply(PreferenceCommand(user_id="alice", action="set_sort", sort_by="score"))
    assert prefs.get("alice").sort_by == SortMode.score


def test_set_sort_none_falls_back_to_category(tmp_path):
    prefs = PreferenceStore(_seed(tmp_path))
    prefs.apply(PreferenceCommand(user_id="alice", action="set_sort", sort_by="score"))
    # A command with no sort_by resets to the default rather than erroring.
    prefs.apply(PreferenceCommand(user_id="alice", action="set_sort"))
    assert prefs.get("alice").sort_by == SortMode.category


def test_set_sort_invalid_mode_rejected(tmp_path):
    prefs = PreferenceStore(_seed(tmp_path))
    # A typed command can't carry a bad mode (pydantic coerces / rejects), so
    # build one bypassing validation to exercise the defensive _validate_sort.
    bad = PreferenceCommand.model_construct(
        user_id="alice", action="set_sort", sort_by="sideways"
    )
    with pytest.raises(PreferenceError):
        prefs.apply(bad)


def test_unsubscribe_then_resubscribe(tmp_path):
    prefs = PreferenceStore(_seed(tmp_path))
    prefs.apply(PreferenceCommand(user_id="alice", action="unsubscribe"))
    assert prefs.get("alice").status == "unsubscribed"
    prefs.apply(PreferenceCommand(user_id="alice", action="resubscribe"))
    assert prefs.get("alice").status == "active"


def test_unknown_action_rejected(tmp_path):
    prefs = PreferenceStore(_seed(tmp_path))
    with pytest.raises(PreferenceError):
        prefs.apply(PreferenceCommand(user_id="alice", action="drop_table"))


def test_unknown_user_rejected(tmp_path):
    prefs = PreferenceStore(_seed(tmp_path))
    with pytest.raises(UnknownUserError):
        prefs.apply(PreferenceCommand(user_id="nobody", action="unsubscribe"))
