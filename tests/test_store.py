"""Store tests: seen-id round-trip + persistence + daily archive."""

import json

from digest.schemas import PaperSummary
from digest.store import Store


def _store(tmp_path):
    return Store(seen_path=tmp_path / "seen.jsonl", archive_dir=tmp_path / "archive")


def _summary(arxiv_id):
    return PaperSummary(
        arxiv_id=arxiv_id,
        title=f"T{arxiv_id}",
        link=f"https://arxiv.org/abs/{arxiv_id}",
        categories=["cs.AI"],
        core_contribution="核心贡献",
    )


def test_mark_and_is_seen_roundtrip(tmp_path):
    store = _store(tmp_path)
    assert not store.is_seen("2606.01234")
    store.mark_seen(["2606.01234"])
    assert store.is_seen("2606.01234")


def test_seen_persists_across_reload(tmp_path):
    _store(tmp_path).mark_seen(["2606.01234", "2606.05678"])
    reloaded = _store(tmp_path)
    assert reloaded.is_seen("2606.01234")
    assert reloaded.is_seen("2606.05678")
    assert not reloaded.is_seen("2606.09999")


def test_is_seen_normalizes_version(tmp_path):
    store = _store(tmp_path)
    store.mark_seen(["2606.01234v2"])
    assert store.is_seen("2606.01234")
    assert store.is_seen("http://arxiv.org/abs/2606.01234v3")


def test_mark_seen_appends_only_new_ids(tmp_path):
    store = _store(tmp_path)
    store.mark_seen(["2606.01234"])
    store.mark_seen(["2606.01234", "2606.05678"])  # first id already known
    lines = (tmp_path / "seen.jsonl").read_text(encoding="utf-8").splitlines()
    ids = [json.loads(line)["arxiv_id"] for line in lines]
    assert ids == ["2606.01234", "2606.05678"]


def test_archive_writes_one_line_per_summary(tmp_path):
    store = _store(tmp_path)
    store.archive_summaries([_summary("2606.01234"), _summary("2606.05678")], "2026-06-15")
    path = tmp_path / "archive" / "2026-06-15.jsonl"
    lines = path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2
    first = json.loads(lines[0])
    assert first["arxiv_id"] == "2606.01234"
    assert first["core_contribution"] == "核心贡献"


def test_archive_empty_writes_nothing(tmp_path):
    store = _store(tmp_path)
    store.archive_summaries([], "2026-06-15")
    assert not (tmp_path / "archive" / "2026-06-15.jsonl").exists()
