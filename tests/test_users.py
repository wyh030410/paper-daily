"""UserStore: locked atomic rewrite, active filtering, bad-line tolerance."""

from digest.schemas import LengthTier, UserProfile
from digest.users import UserStore


def _user(user_id, *, status="active", length=LengthTier.standard):
    return UserProfile(
        user_id=user_id,
        email=f"{user_id}@example.com",
        keywords=["agent"],
        length=length,
        status=status,
        created_date="2026-06-01",
        updated_date="2026-06-01",
    )


def test_save_all_then_load_all_roundtrip(tmp_path):
    store = UserStore(tmp_path / "users.jsonl")
    users = [_user("alice"), _user("bob", length=LengthTier.brief)]
    store.save_all(users)

    loaded = store.load_all()
    assert [u.user_id for u in loaded] == ["alice", "bob"]
    assert loaded[1].length == LengthTier.brief
    # atomic rewrite leaves no temp file behind
    assert not (tmp_path / "users.jsonl.tmp").exists()


def test_load_active_filters_unsubscribed(tmp_path):
    store = UserStore(tmp_path / "users.jsonl")
    store.save_all([_user("alice"), _user("bob", status="unsubscribed")])
    assert [u.user_id for u in store.load_active()] == ["alice"]


def test_load_all_skips_bad_lines(tmp_path):
    path = tmp_path / "users.jsonl"
    good = _user("alice").model_dump_json()
    path.write_text(good + "\n{ not json }\n\n", encoding="utf-8")
    loaded = UserStore(path).load_all()
    assert [u.user_id for u in loaded] == ["alice"]


def test_load_all_missing_file_is_empty(tmp_path):
    assert UserStore(tmp_path / "nope.jsonl").load_all() == []


def test_upsert_replaces_by_user_id(tmp_path):
    store = UserStore(tmp_path / "users.jsonl")
    store.save_all([_user("alice", length=LengthTier.standard)])

    updated = _user("alice", length=LengthTier.comprehensive)
    store.upsert(updated)
    store.upsert(_user("bob"))

    loaded = {u.user_id: u for u in store.load_all()}
    assert len(loaded) == 2
    assert loaded["alice"].length == LengthTier.comprehensive
    assert loaded["bob"].user_id == "bob"


def test_save_all_overwrites_not_appends(tmp_path):
    store = UserStore(tmp_path / "users.jsonl")
    store.save_all([_user("alice"), _user("bob")])
    store.save_all([_user("carol")])  # full rewrite
    assert [u.user_id for u in store.load_all()] == ["carol"]
