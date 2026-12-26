"""The reference case of the library, on the demo playlists and a disposable
collection: 17 sources, one that fails, 11 clear additions and 41 doubtful ones."""

import os
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from demo import server as demo
from pyrekordbox.masterdb.registry import RekordboxAgentRegistry
from starlette.testclient import TestClient

from syncbox import api, repos
from syncbox.safety import process_guard

DISCO, RNB, SOUL = 1, 2, 3
KEYS = ("id", "status", "content_id", "staging_file_path", "review_identity", "tags", "missing_tags")


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(process_guard, "is_rekordbox_running", lambda: False)
    monkeypatch.setattr(RekordboxAgentRegistry, "__enabled__", True)  # restored afterwards
    deps = demo.deps_in(tmp_path, writable=True)
    collection = tmp_path / "collection.db"
    demo.follow_playlists(deps, collection)
    deps.spotify_client = demo.Spotify()
    demo.use_collection(collection, patch=monkeypatch.setattr)
    yield deps, collection, TestClient(api.build_app(deps), base_url="http://127.0.0.1")
    deps.conn.close()


def _waiting(client, source):
    return [t for t in client.get("/api/library/tracks").json()["tracks"]
            if t["source_id"] == source and (t["missing_tags"] or t["status"] == "ready")]


def _send(client, tracks):
    return client.post("/api/library/apply", json={"review": {
        "tracks": [{key: track[key] for key in KEYS} for track in tracks]}})


def _links(collection):
    with closing(sqlite3.connect(collection)) as db:
        return set(db.execute(
            "SELECT s.ContentID, t.Name FROM djmdSongMyTag s JOIN djmdMyTag t ON t.ID = s.MyTagID"))


def test_one_source_out_of_17_fails_and_is_read_alone(env):
    _, _, client = env
    told = client.post("/api/sources/sync").json()
    assert told["summary"]["synced"] == 16
    assert [row["source_id"] for row in told["results"] if row["outcome"] == "failed"] == [SOUL]
    before = {s["id"]: s["last_synced_at"] for s in client.get("/api/sources").json()["sources"]}
    assert client.post(f"/api/sources/{SOUL}/sync").status_code == 200
    after = {s["id"]: s["last_synced_at"] for s in client.get("/api/sources").json()["sources"]}
    assert {i for i in after if after[i] != before[i]} == {SOUL}
    # and reading again moved nothing of the work
    assert (len(_waiting(client, DISCO)), len(_waiting(client, RNB))) == (11, 41)


def test_only_the_reviewed_tracks_get_only_their_missing_tag(env):
    deps, collection, client = env
    before = _links(collection)
    disco = _waiting(client, DISCO)
    assert {tuple(t["current_tags"]) for t in disco} == {("House",)}
    chosen = disco[2:5]
    assert _send(client, chosen).json() == {"imported": 3, "reclassified_missing": []}
    assert _links(collection) - before == {(t["content_id"], "Disco Club") for t in chosen}
    assert before <= _links(collection)
    assert [t["id"] for t in _waiting(client, DISCO)] == [t["id"] for t in disco if t not in chosen]
    assert len(_waiting(client, RNB)) == 41
    assert _send(client, chosen).json()["error"] == "stale_snapshot"  # the same click again
    assert len(list(deps.backups_root.glob("*"))) == 1


@pytest.mark.parametrize("change", ["tags", "rekordbox", "ignored", "gone", "relinked"])
def test_a_plan_that_changed_writes_nothing(env, change):
    deps, collection, client = env
    disco = _waiting(client, DISCO)
    if change == "tags":
        client.post("/api/library/tracks/tags", json={"track_ids": [disco[0]["id"]], "add": ["House"]})
    elif change == "rekordbox":  # someone gave it the tag by hand
        demo_tag = {"content": disco[0]["content_id"]}
        with closing(sqlite3.connect(collection)) as db, db:
            db.execute(
                "INSERT INTO djmdSongMyTag (ID, UUID, MyTagID, ContentID, rb_local_deleted)"
                " SELECT 'by-hand', 'by-hand', ID, :content, 0 FROM djmdMyTag WHERE Name = 'Disco Club'", demo_tag)
    elif change == "ignored":
        client.post(f"/api/library/tracks/{disco[0]['id']}/ignore")
    elif change == "relinked":  # to a recording that waits for the very same tag
        with deps.conn:
            deps.conn.execute("UPDATE library_tracks SET content_id = ? WHERE id = ?",
                              (disco[1]["content_id"], disco[0]["id"]))
    else:
        repos.remove_source(deps.conn, DISCO)
    before = _links(collection)
    refused = _send(client, disco)
    assert (refused.status_code, refused.json()["error"]) == (409, "stale_snapshot")
    assert _links(collection) == before
    assert not list(deps.backups_root.glob("*"))


@pytest.mark.parametrize("change", ["recording", "uuid", "isrc", "file", "source"])
def test_the_same_content_id_cannot_authorize_another_recording(env, change):
    deps, collection, client = env
    plan = _waiting(client, DISCO)
    track, other = plan[:2]
    original_db = collection.stat()
    with closing(sqlite3.connect(collection)) as db, db:
        if change == "recording":
            db.execute(
                "UPDATE djmdContent SET (FolderPath, Title, ISRC) = "
                "(SELECT FolderPath, Title, ISRC FROM djmdContent WHERE ID = ?) WHERE ID = ?",
                (other["content_id"], track["content_id"]),
            )
        elif change == "uuid":
            db.execute("UPDATE djmdContent SET UUID = 'X' || substr(UUID, 2) WHERE ID = ?", (track["content_id"],))
        elif change == "isrc":
            db.execute("UPDATE djmdContent SET ISRC = 'GBABC2600001' WHERE ID = ?", (track["content_id"],))
        elif change == "file":
            path = Path(deps.storage_root) / "collection" / f"{track['content_id']}.wav"
            original = path.stat()
            replacement = path.with_suffix(".new")
            replacement.write_bytes(b"x" * original.st_size)
            os.utime(replacement, ns=(original.st_atime_ns, original.st_mtime_ns))
            replacement.replace(path)
        else:
            deps.conn.execute("UPDATE library_tracks SET title = 'Other' WHERE id = ?", (track["id"],))
    if change == "uuid":
        # A file copy can preserve both attributes used by the snapshot cache.
        assert collection.stat().st_size == original_db.st_size
        os.utime(collection, ns=(original_db.st_atime_ns, original_db.st_mtime_ns))
    before = _links(collection)
    refused = _send(client, plan)
    assert (refused.status_code, refused.json().get("error")) == (409, "stale_snapshot")
    assert _links(collection) == before
    assert not list(deps.backups_root.glob("*"))
    refreshed = _waiting(client, DISCO)[0]
    assert refreshed["review_identity"] != track["review_identity"]
    if change == "recording":
        assert refreshed["matched_version"]["title"] == other["title"]


def test_missing_identity_never_authorizes_a_present_track(env):
    deps, collection, client = env
    track = _waiting(client, DISCO)[0]
    track.pop("review_identity")
    before = _links(collection)
    refused = client.post("/api/library/apply", json={"review": {"tracks": [track]}})
    assert (refused.status_code, refused.json()["error"]) == (409, "stale_snapshot")
    assert _links(collection) == before and not list(deps.backups_root.glob("*"))


def test_a_replacement_during_backup_rolls_back_the_batch(env, monkeypatch):
    deps, collection, client = env
    plan = _waiting(client, DISCO)[:2]
    before = _links(collection)
    opener = api.library_service.open_rekordbox

    def replace_before_open(path):
        audio = Path(deps.storage_root) / "collection" / f"{plan[1]['content_id']}.wav"
        audio.write_bytes(b"replacement")
        return opener(path)

    monkeypatch.setattr(api.library_service, "open_rekordbox", replace_before_open)
    refused = _send(client, plan)
    assert (refused.status_code, refused.json()["error"]) == (409, "stale_snapshot")
    assert _links(collection) == before
    assert len(list(deps.backups_root.glob("*"))) == 1
    assert not api.link_recovery.pending(deps.conn)


def test_an_unrelated_recording_does_not_invalidate_the_review(env):
    _, collection, client = env
    chosen, other = _waiting(client, DISCO)[:2]
    with closing(sqlite3.connect(collection)) as db, db:
        db.execute("UPDATE djmdContent SET Title = 'Other' WHERE ID = ?", (other["content_id"],))
    assert _send(client, [chosen]).json()["imported"] == 1


def test_a_file_that_is_gone_is_reported_and_the_rest_is_written(env, tmp_path):
    _, collection, client = env
    before = _links(collection)
    disco = _waiting(client, DISCO)
    lost = disco[4]
    (tmp_path / "music" / "collection" / f"{lost['content_id']}.wav").unlink()
    assert _send(client, disco).json() == {"imported": 10, "reclassified_missing": [lost["id"]]}
    assert _links(collection) - before == {
        (t["content_id"], "Disco Club") for t in disco if t is not lost}


def test_an_unplugged_drive_changes_no_track(env, tmp_path):
    _, collection, client = env
    disco = _waiting(client, DISCO)
    away = (tmp_path / "music").rename(tmp_path / "away")
    refused = _send(client, disco)
    assert (refused.status_code, refused.json()["message"]) == (409, "storage_unavailable")
    away.rename(tmp_path / "music")
    assert _waiting(client, DISCO) == disco
    assert _send(client, disco).json()["imported"] == 11


@pytest.mark.parametrize("review", [None, {}, {"tracks": []}, {"tracks": [{"id": True}]}, {"tracks": ["1"]}])
def test_nothing_is_written_without_a_plan(env, review):
    _, _, client = env
    assert client.post("/api/library/apply", json={"review": review}).status_code == 400


def test_a_plan_never_holds_the_same_track_twice(env):
    _, _, client = env
    track = _waiting(client, DISCO)[0]
    assert _send(client, [track, track]).status_code == 400


@pytest.mark.parametrize("same_path", [False, True])
def test_another_file_is_another_plan(env, tmp_path, same_path):
    deps, collection, client = env
    track = _waiting(client, DISCO)[0]
    files = [tmp_path / "music" / name for name in ("heard.wav", "other.wav")]
    for file in files:
        file.write_bytes(b"RIFF")
    with deps.conn:
        deps.conn.execute("UPDATE library_tracks SET status = 'ready', content_id = NULL, staging_file_path = ?"
                          " WHERE id = ?", (str(files[0]), track["id"]))
    planned = [t for t in _waiting(client, DISCO) if t["id"] == track["id"]]
    assert planned[0]["staging_file_path"] == str(files[0])
    if same_path:
        files[1].replace(files[0])
    else:
        deps.conn.execute("UPDATE library_tracks SET staging_file_path = ? WHERE id = ?", (str(files[1]), track["id"]))
    before = _links(collection)
    refused = _send(client, planned)
    assert (refused.status_code, refused.json()["error"]) == (409, "stale_snapshot")
    assert _links(collection) == before
    assert not list(deps.backups_root.glob("*"))


def test_a_collection_that_cannot_be_read_is_no_change_of_plan(env, monkeypatch):
    deps, collection, client = env
    disco, before = _waiting(client, DISCO), _links(collection)

    def locked(*_):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(deps.cache(), "get", locked)
    assert client.get("/api/library/tracks").status_code == 200  # the list still shows
    client = TestClient(client.app, base_url="http://127.0.0.1", raise_server_exceptions=False)
    refused = _send(client, disco)
    assert refused.status_code == 500 and "stale_snapshot" not in refused.text
    assert _links(collection) == before


def test_a_tag_without_a_name_or_twice_the_same_is_read_once(env, monkeypatch):
    deps, _, client = env
    track = _waiting(client, DISCO)[0]
    read = deps.cache().get
    monkeypatch.setattr(deps.cache(), "get", lambda root: [
        {**row, "tags": [None, "House", "", "House"]} if row["content_id"] == track["content_id"] else row
        for row in read(root)])
    now = next(t for t in client.get("/api/library/tracks").json()["tracks"] if t["id"] == track["id"])
    assert (now["current_tags"], now["missing_tags"]) == (["House"], ["Disco Club"])


def test_the_log_tells_what_was_written_and_which_playlist_failed(env, tmp_path, caplog):
    _, _, client = env
    caplog.set_level("INFO")
    client.post("/api/sources/sync")
    assert f"playlist {SOUL} not read: 503" in caplog.text
    disco = _waiting(client, DISCO)
    (tmp_path / "music" / "collection" / f"{disco[4]['content_id']}.wav").unlink()
    _send(client, disco)
    assert "library apply: 11 planned, 10 written, 1 not found any more" in caplog.text
    assert "Soul Club" not in caplog.text and "Disco Club" not in caplog.text


def test_a_quota_refusal_says_so_for_one_playlist_too(env):
    deps, _, client = env

    def refuse(*_args, **_kwargs):
        raise api.SpotifyApiError(429, "provider_rate_limited", error_code="QUOTA_EXCEEDED")

    for name in [n for n in dir(deps.spotify_client) if not n.startswith("_")]:
        if callable(getattr(deps.spotify_client, name)):
            setattr(deps.spotify_client, name, refuse)
    refused = client.post(f"/api/sources/{SOUL}/sync")
    assert (refused.status_code, refused.json()["error_code"]) == (502, "QUOTA_EXCEEDED")


def test_the_order_of_the_plan_is_kept(env):
    deps, _, client = env
    waiting = _waiting(client, DISCO)
    plan = [{key: t[key] for key in KEYS} for t in waiting[5:] + waiting[:5]]
    assert list(api._reviewed_library_tracks(deps, {"review": {"tracks": plan}})) == [t["id"] for t in plan]
