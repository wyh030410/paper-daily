"""End-to-end graph tests with mocked LLM / network / stores (S5 per-user).

Covers: per-user content divergence, length-tier sizing, summarize-once dedup
across users, per-user seen/archive, single-user failure isolation, and both
empty-result strategies. No real network or LLM is touched.
"""

import json

import pytest

from config.settings import Settings
from digest.graph import build_graph
from digest.schemas import KeywordGroup, LengthTier, Paper, PaperSummary, UserProfile
from digest.store import Store


# ---- fakes -----------------------------------------------------------------

class FakeSource:
    def __init__(self, papers):
        self._papers = papers

    def fetch(self, categories, run_date):
        return list(self._papers)


class FakeUserStore:
    def __init__(self, users):
        self._users = users

    def load_active(self):
        return [u for u in self._users if u.status == "active"]


class Recorder:
    def __init__(self, *, fail=False):
        self.calls = []
        self._fail = fail

    def send(self, **kwargs):
        if self._fail:
            raise RuntimeError("boom")
        self.calls.append(kwargs)


# Records every batch handed to summarize, to prove cross-user dedup.
_summarize_batches = []


def _fake_summarize(papers, llm, **kwargs):
    _summarize_batches.append([p.arxiv_id for p in papers])
    return [
        PaperSummary(
            arxiv_id=p.arxiv_id,
            title=p.title,
            link=p.link,
            categories=p.categories,
            core_contribution="贡献",
        )
        for p in papers
    ]


def _paper(arxiv_id, title):
    return Paper(
        arxiv_id=arxiv_id,
        title=title,
        abstract=title,
        link=f"https://arxiv.org/abs/{arxiv_id}",
        categories=["cs.AI"],
        announced_date="2026-06-15",
    )


def _user(user_id, *, keywords=None, length=LengthTier.standard, status="active"):
    # Wrap the test's flat keyword list into a single weight-1.0 group, which
    # reproduces the old flat "keep on any hit" semantics (S6.1).
    groups = [KeywordGroup(name="kw", keywords=list(keywords), weight=1.0)] if keywords else []
    return UserProfile(
        user_id=user_id,
        email=f"{user_id}@example.com",
        keyword_groups=groups,
        categories=None,
        length=length,
        status=status,
        created_date="2026-06-01",
        updated_date="2026-06-01",
    )


def _settings(strategy="placeholder"):
    return Settings(
        categories=["cs.AI"],
        keyword_groups={"agent": ["agent"]},
        top_n=30,
        empty_result_strategy=strategy,
    )


@pytest.fixture(autouse=True)
def _patch_summarize(monkeypatch):
    _summarize_batches.clear()
    monkeypatch.setattr("digest.nodes.summarize_papers", _fake_summarize)


def _run(tmp_path, papers, users, *, strategy="placeholder", fail_users=(), notifier_factory=None):
    stores = {}
    recorders = {}

    def store_factory(uid):
        if uid not in stores:
            base = tmp_path / "users" / uid
            stores[uid] = Store(base / "seen.jsonl", base / "archive")
        return stores[uid]

    def default_notifier_factory(user):
        rec = recorders.setdefault(
            user.user_id, Recorder(fail=user.user_id in fail_users)
        )
        return [("rec", rec)]

    notifier_factory = notifier_factory or default_notifier_factory

    app = build_graph(
        _settings(strategy),
        source=FakeSource(papers),
        llm=object(),
        user_store=FakeUserStore(users),
        store_factory=store_factory,
        notifier_factory=notifier_factory,
    )
    state = app.invoke({"run_date": "2026-06-15"})
    return state, stores, recorders


def _archived_ids(store_base):
    archive = store_base / "archive" / "2026-06-15.jsonl"
    if not archive.exists():
        return []
    return [json.loads(line)["arxiv_id"] for line in archive.read_text("utf-8").splitlines()]


# ---- tests -----------------------------------------------------------------

def test_normal_flow_archives_and_marks_seen_per_user(tmp_path):
    papers = [_paper("2606.01234", "An agent paper"), _paper("2606.05678", "agent loops")]
    state, stores, recorders = _run(tmp_path, papers, [_user("alice", keywords=["agent"])])

    assert len(recorders["alice"].calls) == 1
    assert state["user_digests"]["alice"]["delivery_status"] == {"rec": "ok"}
    assert _archived_ids(tmp_path / "users" / "alice") == ["2606.01234", "2606.05678"]
    assert stores["alice"].is_seen("2606.01234") and stores["alice"].is_seen("2606.05678")


def test_two_users_different_keywords_get_different_content(tmp_path):
    papers = [_paper("2606.01111", "An agent paper"), _paper("2606.02222", "A robot paper")]
    users = [_user("alice", keywords=["agent"]), _user("bob", keywords=["robot"])]
    _, _, recorders = _run(tmp_path, papers, users)

    alice_txt = recorders["alice"].calls[0]["plaintext"]
    bob_txt = recorders["bob"].calls[0]["plaintext"]
    assert "agent paper" in alice_txt and "robot paper" not in alice_txt
    assert "robot paper" in bob_txt and "agent paper" not in bob_txt


def test_length_tier_controls_count(tmp_path):
    papers = [_paper(f"2606.{i:05d}", "agent study") for i in range(50)]
    users = [
        _user("brief", keywords=["agent"], length=LengthTier.brief),
        _user("standard", keywords=["agent"], length=LengthTier.standard),
        _user("comprehensive", keywords=["agent"], length=LengthTier.comprehensive),
    ]
    state, _, _ = _run(tmp_path, papers, users)
    ud = state["user_digests"]
    assert len(ud["brief"]["selected"]) == 5
    assert len(ud["standard"]["selected"]) == 15
    assert len(ud["comprehensive"]["selected"]) == 40


def test_shared_paper_summarized_once_across_users(tmp_path):
    # One paper matches both users' keywords.
    papers = [_paper("2606.07777", "agent loops")]
    users = [_user("alice", keywords=["agent"]), _user("bob", keywords=["loops"])]
    _, _, recorders = _run(tmp_path, papers, users)

    # Both users received it...
    assert "agent loops" in recorders["alice"].calls[0]["plaintext"]
    assert "agent loops" in recorders["bob"].calls[0]["plaintext"]
    # ...but it was only summarized once (single batch, single id).
    assert _summarize_batches == [["2606.07777"]]


def test_single_user_failure_isolated(tmp_path):
    papers = [_paper("2606.01234", "An agent paper")]
    users = [_user("alice", keywords=["agent"]), _user("bob", keywords=["agent"])]
    state, stores, recorders = _run(tmp_path, papers, users, fail_users={"bob"})

    # alice delivered + seen marked
    assert state["user_digests"]["alice"]["delivery_status"] == {"rec": "ok"}
    assert stores["alice"].is_seen("2606.01234")
    # bob failed: status records the error, seen NOT marked (re-deliverable)
    assert state["user_digests"]["bob"]["delivery_status"]["rec"].startswith("err:")
    assert not stores["bob"].is_seen("2606.01234")


def test_partial_channel_failure_still_delivers_and_marks_seen(tmp_path):
    # One user, two channels: email fails, ilink succeeds. Not ALL failed, so
    # the healthy channel gets the digest and seen is still marked.
    papers = [_paper("2606.01234", "An agent paper")]
    good = Recorder()
    bad = Recorder(fail=True)

    def notifier_factory(user):
        return [("email", bad), ("ilink", good)]

    state, stores, _ = _run(
        tmp_path, papers, [_user("alice", keywords=["agent"])],
        notifier_factory=notifier_factory,
    )
    status = state["user_digests"]["alice"]["delivery_status"]
    assert status["email"].startswith("err:") and status["ilink"] == "ok"
    assert len(good.calls) == 1
    assert stores["alice"].is_seen("2606.01234")


def test_per_user_dedup_skips_seen(tmp_path):
    papers = [_paper("2606.01234", "An agent paper"), _paper("2606.05678", "agent loops")]
    user = _user("alice", keywords=["agent"])
    # pre-seed alice's store
    base = tmp_path / "users" / "alice"
    Store(base / "seen.jsonl", base / "archive").mark_seen(["2606.01234"])

    _, stores, recorders = _run(tmp_path, papers, [user])
    txt = recorders["alice"].calls[0]["plaintext"]
    assert "agent loops" in txt and "An agent paper" not in txt
    assert _archived_ids(base) == ["2606.05678"]


def test_empty_result_placeholder_delivers_notice(tmp_path):
    papers = [_paper("2606.09999", "a paper about crystals")]
    _, _, recorders = _run(tmp_path, papers, [_user("alice", keywords=["agent"])], strategy="placeholder")
    assert len(recorders["alice"].calls) == 1
    assert "今日无相关更新" in recorders["alice"].calls[0]["plaintext"]


def test_empty_result_skip_does_not_deliver(tmp_path):
    papers = [_paper("2606.09999", "a paper about crystals")]
    state, _, recorders = _run(tmp_path, papers, [_user("alice", keywords=["agent"])], strategy="skip")
    assert recorders.get("alice") is None or recorders["alice"].calls == []
    assert state["user_digests"]["alice"]["delivery_status"] == {}
    assert not (tmp_path / "users" / "alice" / "archive" / "2026-06-15.jsonl").exists()
