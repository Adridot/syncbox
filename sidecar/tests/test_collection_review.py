"""The four checks of the collection, on the demo's disposable one: what is
reviewed is what is written, and an unplugged drive costs nothing."""

import sqlite3
from contextlib import closing

import pytest
from demo import server as demo
from pyrekordbox.db6.registry import RekordboxAgentRegistry
from starlette.testclient import TestClient

from syncbox import api, missing_service
from syncbox.safety import process_guard

WRITES = [
    ("post", "/api/duplicates/resolve", {
        "keeper_content_id": "cargo-a", "loser_content_ids": ["cargo-b"], "fingerprint": []}),
    ("post", "/api/missing/collection/perdu/remove", {}),
    ("post", "/api/missing/collection/perdu/relink", {"path": "/x.wav", "anlz_consent": True}),
    ("post", "/api/untagged/tag", {"tags": {"verre-b": ["House"]}, "fingerprint": []}),
    ("post", "/api/untagged/delete", {"content_ids": ["verre-b"]}),
    ("post", "/api/smartfixes/execute", {"payload": [], "fingerprint": []}),
]


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(process_guard, "is_rekordbox_running", lambda: False)
    monkeypatch.setattr(RekordboxAgentRegistry, "__enabled__", True)  # restored afterwards
    deps = demo.deps_in(tmp_path, writable=True)
    collection = tmp_path / "collection.db"
    demo.follow_playlists(deps, collection)
    demo.play_checks(deps, collection)
    demo.use_collection(collection, patch=monkeypatch.setattr)
    yield deps, collection, TestClient(api.build_app(deps), base_url="http://127.0.0.1")
    deps.conn.close()


def _rows(collection, sql):
    with closing(sqlite3.connect(collection)) as db:
        return db.execute(sql).fetchall()


def _everything(collection):
    return collection.read_bytes()


def _club(collection):
    return _rows(collection, "SELECT TrackNo, ContentID FROM djmdSongPlaylist"
                             " WHERE PlaylistID = 'club' AND rb_local_deleted = 0 ORDER BY TrackNo")


def _tags(collection, content):
    return {name for (name,) in _rows(collection, "SELECT t.Name FROM djmdSongMyTag s JOIN djmdMyTag t"
            f" ON t.ID = s.MyTagID WHERE s.ContentID = '{content}' AND s.rb_local_deleted = 0")}


def _group(client, content):
    listed = client.get("/api/duplicates").json()
    group = next(g for g in listed["groups"] if content in {m["content_id"] for m in g["members"]})
    return group, listed["fingerprint"]


def test_a_merge_does_what_its_review_shows(env, tmp_path):
    _, collection, client = env
    group, fingerprint = _group(client, "cargo-a")
    kept, replaced = group["members"]
    assert (group["blocked_reason"], kept["content_id"], replaced["content_id"]) == (None, "cargo-a", "cargo-b")
    assert replaced["playlists"] == [{"id": "club", "name": "Club", "positions": [3, 8]}]
    before = _club(collection)
    done = client.post("/api/duplicates/resolve", json={
        "keeper_content_id": "cargo-a", "loser_content_ids": ["cargo-b"], "fingerprint": fingerprint})
    assert done.status_code == 200, done.json()
    assert _club(collection) == [(n, "cargo-a" if c == "cargo-b" else c) for n, c in before]
    assert _tags(collection, "cargo-a") == {"House", "Favoris"}
    assert _rows(collection, "SELECT ContentID FROM djmdCue WHERE ContentID LIKE 'cargo%'") == [("cargo-a",)] * 2
    assert all((tmp_path / "music" / "collection" / f"cargo-{c}.wav").is_file() for c in "ab")


def test_cue_points_on_two_copies_block_the_merge(env):
    deps, collection, client = env
    group, fingerprint = _group(client, "verre-a")
    assert group["blocked_reason"] == "multiple_cued_tracks"
    before = _everything(collection)
    for keep, drop in (("verre-a", "verre-b"), ("verre-b", "verre-a")):
        refused = client.post("/api/duplicates/resolve", json={
            "keeper_content_id": keep, "loser_content_ids": [drop], "fingerprint": fingerprint})
        assert (refused.status_code, refused.json()["message"]) == (409, "duplicate_cues")
    assert _everything(collection) == before and not list(deps.backups_root.glob("*"))


def test_a_file_on_an_unplugged_drive_is_not_a_lost_file(env):
    deps, collection, client = env
    summary = client.get("/api/collection/summary").json()
    assert (summary["missing"], summary["unplugged"]) == (1, 1)
    entries = {e["id"]: e for e in client.get("/api/missing/collection").json()["entries"]}
    assert {i: e["drive"] for i, e in entries.items()} == {"perdu": None, "loin": "DEMO-TOUR"}
    assert entries["loin"]["acquisition"]["reason"] == "drive_unplugged"
    before = _everything(collection)
    refused = client.post("/api/missing/collection/loin/remove", json={})
    assert (refused.status_code, refused.json()["message"]) == (409, "drive_unplugged")
    with pytest.raises(api.ConflictError, match="drive_unplugged"):
        api._acquisition_entry(deps, "collection", "loin")
    assert _everything(collection) == before and not list(deps.backups_root.glob("*"))
    assert client.post("/api/missing/collection/perdu/remove", json={}).status_code == 200


def test_an_empty_mount_folder_is_an_unplugged_drive(tmp_path, monkeypatch):
    row = {"file_missing": True, "file_path": "/Volumes/TOUR/a.wav"}
    monkeypatch.setattr(missing_service.os.path, "ismount", lambda path: False)
    assert missing_service.unplugged_drive(row, tmp_path) == "TOUR"
    monkeypatch.setattr(missing_service.os.path, "ismount", lambda path: True)
    assert missing_service.unplugged_drive(row, tmp_path) is None
    assert missing_service.unplugged_drive({**row, "file_path": "/music/a.wav"}, tmp_path) is None
    away = tmp_path / "away"
    assert missing_service.unplugged_drive({**row, "file_path": str(away / "a.wav")}, away) == "away"


@pytest.mark.parametrize("method, path, body", WRITES)
def test_without_the_storage_nothing_is_written(env, tmp_path, method, path, body):
    deps, collection, client = env
    before = _everything(collection)
    (tmp_path / "music").rename(tmp_path / "away")
    refused = getattr(client, method)(path, json=body)
    assert (refused.status_code, refused.json()["message"]) == (409, "storage_unavailable")
    assert _everything(collection) == before
    assert not (tmp_path / "music").exists()  # not even a folder for a backup


def test_a_file_that_came_back_is_neither_removed_nor_replaced(env, tmp_path):
    deps, collection, client = env
    folder = tmp_path / "music" / "collection"
    other = folder / "cargo-a.wav"
    demo.silent_file(folder / "perdu.wav")
    before = _everything(collection)
    for path, body in (("remove", {}), ("relink", {"path": str(other), "anlz_consent": True})):
        refused = client.post(f"/api/missing/collection/perdu/{path}", json=body)
        assert (refused.status_code, refused.json()["message"]) == (409, "file_is_back")
    assert _everything(collection) == before and not list(deps.backups_root.glob("*"))


def test_only_the_tags_reviewed_are_written_and_only_once(env):
    deps, collection, client = env
    listed = client.get("/api/untagged").json()
    assert {t["content_id"] for t in listed["tracks"]} >= {"verre-b", "names-3"}
    plan = {"tags": {"verre-b": ["House"]}, "fingerprint": listed["fingerprint"]}
    before = _rows(collection, "SELECT ContentID, MyTagID FROM djmdSongMyTag")
    assert client.post("/api/untagged/tag", json=plan).json() == {"tagged": ["verre-b"]}
    assert len(_rows(collection, "SELECT ContentID, MyTagID FROM djmdSongMyTag")) == len(before) + 1
    assert _tags(collection, "verre-b") == {"House"}
    again = client.post("/api/untagged/tag", json=plan)
    assert (again.status_code, again.json()["error"]) == (409, "stale_snapshot")
    assert client.post("/api/untagged/tag", json={"tags": plan["tags"]}).status_code == 400
    assert len(list(deps.backups_root.glob("*"))) == 1


def test_names_are_cleaned_as_previewed_or_not_at_all(env):
    _, collection, client = env
    dry = client.get("/api/smartfixes").json()
    assert set(dry["tracks"]) == {"names-1", "names-2", "names-3"}
    before = dict(_rows(collection, "SELECT ID, Title FROM djmdContent"))
    plan = {"payload": [c for c in dry["payload"] if c["content_id"] == "names-2"],
            "fingerprint": dry["fingerprint"]}
    assert client.post("/api/smartfixes/execute", json=plan).status_code == 200
    after = dict(_rows(collection, "SELECT ID, Title FROM djmdContent"))
    assert {i: after[i] for i in after if after[i] != before[i]} == {"names-2": "Sel & Fer"}
    stale = client.post("/api/smartfixes/execute", json={**dry, "payload": dry["payload"]})
    assert (stale.status_code, stale.json()["error"]) == (409, "stale_snapshot")
    assert dict(_rows(collection, "SELECT ID, Title FROM djmdContent")) == after
