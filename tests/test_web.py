"""Web preference center: token gating, CSRF, GET-safe / POST-mutates."""

import pytest
from fastapi.testclient import TestClient

from config.settings import Settings
from digest import tokens
from digest.schemas import KeywordGroup, LengthTier, SortMode, UserProfile
from digest.users import UserStore
from web.app import create_app
from web.security import issue_csrf

SECRET = "web-test-secret"


def _profile(user_id, *, self_service=True, status="active"):
    return UserProfile(
        user_id=user_id,
        email=f"{user_id}@example.com",
        keyword_groups=[KeywordGroup(name="agent", keywords=["agent"], weight=1.0)],
        length=LengthTier.standard,
        self_service=self_service,
        status=status,
        created_date="2026-06-01",
        updated_date="2026-06-01",
    )


@pytest.fixture
def env(tmp_path):
    store = UserStore(tmp_path / "users.jsonl")
    store.save_all([
        _profile("alice", self_service=True),
        _profile("gated", self_service=False),
    ])
    settings = Settings(
        categories=[],
        keyword_groups={"agent": ["agent", "agentic"], "rl": ["RLHF"]},
        group_weights={"agent": 1.0, "rl": 0.8},
        data_dir=tmp_path,
        pref_token_secret=SECRET,
        public_base_url="https://prefs.example.com",
    )
    client = TestClient(create_app(settings))
    return client, store


def _token(user_id):
    return tokens.sign(user_id, SECRET)


# --------------------------- gating ---------------------------

def test_invalid_token_rejected(env):
    client, _ = env
    assert client.get("/prefs?token=garbage").status_code == 404


def test_whitelisted_token_renders_prefilled(env):
    client, _ = env
    r = client.get(f"/prefs?token={_token('alice')}")
    assert r.status_code == 200
    assert "agent" in r.text  # current group keyword embedded for the JS editor


def test_defaults_json_available_for_load_button(env):
    client, _ = env
    r = client.get(f"/prefs?token={_token('alice')}")
    # Global keywords.yaml groups are shipped to the page for "load defaults".
    assert "agentic" in r.text and "RLHF" in r.text


def test_non_whitelisted_user_rejected_even_with_valid_token(env):
    client, _ = env
    # 'gated' has a perfectly valid signed token but self_service=False.
    assert client.get(f"/prefs?token={_token('gated')}").status_code == 404


# --------------------------- GET is safe ---------------------------

def test_get_does_not_mutate(env):
    client, store = env
    before = {u.user_id: u.model_dump() for u in store.load_all()}
    client.get(f"/prefs?token={_token('alice')}")
    client.get(f"/unsubscribe?token={_token('alice')}")
    after = {u.user_id: u.model_dump() for u in store.load_all()}
    assert before == after


# --------------------------- POST /prefs + CSRF ---------------------------

def test_post_prefs_without_csrf_rejected(env):
    client, store = env
    r = client.post("/prefs", data={
        "token": _token("alice"), "csrf_token": "", "length": "brief",
        "group_name": ["rl"], "group_weight": ["0.8"], "group_keywords": ["rl"],
        "min_score": "1",
    })
    assert r.status_code == 400
    assert store.load_all()[0].keyword_groups[0].name == "agent"  # unchanged


def test_post_prefs_with_csrf_mutates(env):
    client, store = env
    r = client.post("/prefs", data={
        "token": _token("alice"),
        "csrf_token": issue_csrf("alice", SECRET),
        "group_name": ["rl", "agent"],
        "group_weight": ["0.8", "1"],
        "group_keywords": ["RLHF\ndiffusion", "agent"],
        "min_score": "0.5",
        "length": "comprehensive",
    })
    assert r.status_code == 200
    saved = {u.user_id: u for u in store.load_all()}["alice"]
    assert [(g.name, g.weight, g.keywords) for g in saved.keyword_groups] == [
        ("rl", 0.8, ["RLHF", "diffusion"]),
        ("agent", 1.0, ["agent"]),
    ]
    assert saved.min_score == 0.5
    assert saved.length == LengthTier.comprehensive


def test_post_prefs_empty_card_dropped(env):
    client, store = env
    # A trailing blank card (no name, no keywords) must not trip validation.
    r = client.post("/prefs", data={
        "token": _token("alice"),
        "csrf_token": issue_csrf("alice", SECRET),
        "group_name": ["rl", ""],
        "group_weight": ["1", "1"],
        "group_keywords": ["RLHF", ""],
        "min_score": "1",
        "length": "standard",
    })
    assert r.status_code == 200
    saved = {u.user_id: u for u in store.load_all()}["alice"]
    assert [g.name for g in saved.keyword_groups] == ["rl"]


def test_post_prefs_tampered_length_rejected(env):
    client, store = env
    r = client.post("/prefs", data={
        "token": _token("alice"),
        "csrf_token": issue_csrf("alice", SECRET),
        "group_name": ["rl"], "group_weight": ["1"], "group_keywords": ["rl"],
        "min_score": "1",
        "length": "enormous",  # not a valid tier
    })
    assert r.status_code == 400
    # Both commands are built before any mutation, so a bad tier leaves the
    # seeded group + length untouched (no half-apply).
    saved = {u.user_id: u for u in store.load_all()}["alice"]
    assert saved.keyword_groups[0].name == "agent"
    assert saved.length == LengthTier.standard


def test_post_prefs_too_many_groups_rejected(env):
    client, store = env
    n = 11  # > MAX_GROUPS (10)
    r = client.post("/prefs", data={
        "token": _token("alice"),
        "csrf_token": issue_csrf("alice", SECRET),
        "group_name": [f"g{i}" for i in range(n)],
        "group_weight": ["1"] * n,
        "group_keywords": [f"k{i}" for i in range(n)],
        "min_score": "1", "length": "standard",
    })
    assert r.status_code == 400
    assert store.load_all()[0].keyword_groups[0].name == "agent"  # unchanged


def test_post_prefs_persists_sort_mode(env):
    client, store = env
    r = client.post("/prefs", data={
        "token": _token("alice"),
        "csrf_token": issue_csrf("alice", SECRET),
        "group_name": ["agent"], "group_weight": ["1"], "group_keywords": ["agent"],
        "min_score": "1", "length": "standard",
        "sort_by": "score",
    })
    assert r.status_code == 200
    assert {u.user_id: u for u in store.load_all()}["alice"].sort_by == SortMode.score
    # Re-render reflects the saved choice as the selected option.
    assert 'value="score" selected' in r.text


def test_post_prefs_invalid_sort_rejected(env):
    client, store = env
    r = client.post("/prefs", data={
        "token": _token("alice"),
        "csrf_token": issue_csrf("alice", SECRET),
        "group_name": ["agent"], "group_weight": ["1"], "group_keywords": ["agent"],
        "min_score": "1", "length": "standard",
        "sort_by": "sideways",  # not a valid mode
    })
    assert r.status_code == 400
    # No half-apply: seeded sort mode (default) stays put.
    assert {u.user_id: u for u in store.load_all()}["alice"].sort_by == SortMode.category


# --------------------------- unsubscribe ---------------------------

def test_post_unsubscribe_sets_status(env):
    client, store = env
    # One-click: no CSRF token in the body (RFC 8058 MUA POST).
    r = client.post("/unsubscribe", data={"token": _token("alice")})
    assert r.status_code == 200
    assert {u.user_id: u for u in store.load_all()}["alice"].status == "unsubscribed"


def test_unsubscribe_get_does_not_change_state(env):
    client, store = env
    client.get(f"/unsubscribe?token={_token('alice')}")
    assert {u.user_id: u for u in store.load_all()}["alice"].status == "active"
