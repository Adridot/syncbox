"""The four checks of the collection, on the demo's disposable one: what is
reviewed is what is written, and an unplugged drive costs nothing."""

import sqlite3
from contextlib import closing

import pytest
from demo import server as demo
from pyrekordbox.masterdb.registry import RekordboxAgentRegistry
from starlette.testclient import TestClient

from syncbox import api, missing_service
from syncbox.safety import paths, process_guard

WRITES = [
    ("post", "/api/duplicates/resolve", {
        "keeper_content_id": "cargo-a", "loser_content_ids": ["cargo-b"], "fingerprint": []}),
    ("post", "/api/missing/collection/perdu/remove", {}),
    ("post", "/api/missing/collection/perdu/relink", {"path": "/x.wav", "anlz_consent": True}),
    ("post", "/api/untagged/tag", {"tags": {"verre-b": ["House"]}, "fingerprint": []}),
    ("post", "/api/untagged/delete", {"content_ids": ["verre-b"]}),
    ("post", "/api/smartfixes/execute", {"payload": [], "fingerprint": []}),
    ("post", "/api/acquisition/jobs", {
        "scope": "collection", "content_id": "ailleurs", "relink": True, "anlz_consent": True}),
    ("post", "/api/performances/1/export-playlist", {"plan": {}}),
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


def _change(collection, sql, *values):
    with closing(sqlite3.connect(collection)) as db, db:
        assert db.execute(sql, values).rowcount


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
    assert (summary["missing"], summary["unreachable"]) == (1, 1)
    entries = {e["id"]: e for e in client.get("/api/missing/collection").json()["entries"]}
    assert {i: e["unreachable"] for i, e in entries.items()} == {
        "perdu": None, "loin": {"reason": "drive_unplugged", "name": "DEMO-TOUR"}}
    assert entries["loin"]["acquisition"]["reason"] == "drive_unplugged"
    assert (entries["loin"]["purchase_links"], entries["loin"]["relink_candidates"]) == ([], [])
    before = _everything(collection)
    refused = client.post("/api/missing/collection/loin/remove", json={})
    assert (refused.status_code, refused.json()["message"]) == (409, "drive_unplugged")
    with pytest.raises(api.ConflictError, match="drive_unplugged"):
        api._acquisition_entry(deps, "collection", "loin")
    assert _everything(collection) == before and not list(deps.backups_root.glob("*"))
    assert client.post("/api/missing/collection/perdu/remove", json={}).status_code == 200


def test_an_entry_without_a_tag_is_not_removed_either_while_its_drive_is_unplugged(env):
    deps, collection, client = env
    _change(collection, "DELETE FROM djmdSongMyTag WHERE ContentID = 'loin'")
    listed = {t["content_id"]: t for t in client.get("/api/untagged").json()["tracks"]}
    assert listed["loin"]["unreachable"] == {"reason": "drive_unplugged", "name": "DEMO-TOUR"}
    assert listed["verre-b"] == {
        "content_id": "verre-b", "title": "Verre fumé", "artist": "Sélène",
        "category": "dup_of_tagged", "unreachable": None}
    before = _everything(collection)
    refused = client.post("/api/untagged/delete", json={"content_ids": ["verre-b", "loin"]})
    assert (refused.status_code, refused.json()["message"]) == (409, "drive_unplugged")
    assert _everything(collection) == before and not list(deps.backups_root.glob("*"))


def test_a_file_that_cannot_be_read_is_not_a_lost_file(env, tmp_path):
    """A failing disk, or a folder macOS keeps closed: exists() says no as well."""
    deps, collection, client = env
    closed = tmp_path / "closed"
    demo.silent_file(closed / "a.wav")
    _change(collection, "UPDATE djmdContent SET FolderPath = ? WHERE ID = 'perdu'", str(closed / "a.wav"))
    closed.chmod(0)
    try:
        entries = {e["id"]: e for e in client.get("/api/missing/collection").json()["entries"]}
        assert entries["perdu"]["unreachable"] == {"reason": "file_unreadable", "name": "a.wav"}
        refused = client.post("/api/missing/collection/perdu/remove", json={})
        assert (refused.status_code, refused.json()["message"]) == (409, "file_unreadable")
    finally:
        closed.chmod(0o700)


def test_an_empty_mount_folder_is_an_unplugged_drive(tmp_path, monkeypatch):
    row = {"file_missing": True, "file_path": "/Volumes/TOUR/a.wav"}
    monkeypatch.setattr(paths.os.path, "ismount", lambda path: False)
    assert missing_service.unreachable(row, tmp_path) == {"reason": "drive_unplugged", "name": "TOUR"}
    monkeypatch.setattr(paths.os.path, "ismount", lambda path: True)
    assert missing_service.unreachable(row, tmp_path) is None
    assert missing_service.unreachable({**row, "file_path": "/music/a.wav"}, tmp_path) is None


def test_a_music_folder_that_moved_is_not_called_a_drive(tmp_path):
    away = tmp_path / "away"
    row = {"file_missing": True, "file_path": str(away / "a.wav")}
    assert missing_service.unreachable(row, away) == {"reason": "storage_unavailable", "name": str(away)}


@pytest.mark.parametrize("method, path, body", WRITES)
def test_without_the_storage_nothing_is_written(env, tmp_path, method, path, body):
    deps, collection, client = env
    # lost outside the music folder: nothing else would stop its download
    _change(collection, "UPDATE djmdContent SET ID = 'ailleurs', FolderPath = '/gone/a.wav' WHERE ID = 'names-1'")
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


def test_only_audio_takes_the_place_of_a_lost_file(env, tmp_path):
    deps, collection, client = env
    _change(collection, "UPDATE djmdContent SET FolderPath = '/gone/a.aac' WHERE ID = 'perdu'")
    before = _everything(collection)
    (tmp_path / "notes.txt").write_text("not audio")
    demo.silent_file(tmp_path / "found.ogg")
    demo.silent_file(tmp_path / "found.aac")

    def relink(name, **consent):
        return client.post("/api/missing/collection/perdu/relink", json={"path": str(tmp_path / name), **consent})

    for name in ("notes.txt", "found.ogg"):  # said before the consent is asked for
        assert (relink(name).status_code, relink(name).json()["message"]) == (400, "invalid_local_audio_file")
    assert relink("found.aac").status_code == 428
    assert _everything(collection) == before and not list(deps.backups_root.glob("*"))
    # not a type Syncbox imports, but the one this entry already has
    assert relink("found.aac", anlz_consent=True).status_code == 200
    assert _rows(collection, "SELECT FolderPath FROM djmdContent WHERE ID = 'perdu'") == [
        (str((tmp_path / "found.aac").resolve()),)]


def test_the_review_of_a_merge_knows_what_the_engine_knows(env, tmp_path):
    """Deleted places do not move, two tags can have the same name, a copy can be
    out of reach, or chosen by the user for a followed track."""
    deps, collection, client = env
    _change(collection, "UPDATE djmdSongPlaylist SET rb_local_deleted = 1 WHERE ID = 'club-8'")
    _change(collection, "UPDATE djmdMyTag SET Name = 'House' WHERE Name = 'Favoris'")
    chosen = tmp_path / "music" / "collection" / "cargo-b.wav"
    deps.conn.execute(
        "UPDATE library_tracks SET content_id = 'cargo-b', selected_local_path = ?, selected_local_sha256 = ?"
        " WHERE id = (SELECT MIN(id) FROM library_tracks)", (str(chosen), api._file_sha256(chosen)))
    group, fingerprint = _group(client, "cargo-a")
    kept, other = sorted(group["members"], key=lambda m: m["content_id"])
    assert other["playlists"] == [{"id": "club", "name": "Club", "positions": [3]}]
    assert kept["tags"] == other["tags"] == ["House"] and kept["tag_ids"] != other["tag_ids"]
    assert (kept["replaces_selection"], other["replaces_selection"]) == (True, False)
    refused = client.post("/api/duplicates/resolve", json={
        "keeper_content_id": "cargo-a", "loser_content_ids": ["cargo-b"], "fingerprint": fingerprint})
    assert (refused.status_code, refused.json()["message"]) == (409, "duplicate_selected_recording")

    _change(collection, "UPDATE djmdContent SET FolderPath = '/Volumes/DEMO-TOUR/b.wav' WHERE ID = 'cargo-b'")
    _change(collection, "UPDATE djmdPlaylist SET rb_local_deleted = 1 WHERE ID = 'club'")
    group, _ = _group(client, "cargo-a")
    kept, other = sorted(group["members"], key=lambda m: m["content_id"])
    assert other["unreachable"] == {"reason": "drive_unplugged", "name": "DEMO-TOUR"}
    assert other["playlists"] == [] and kept["unreachable"] is None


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
