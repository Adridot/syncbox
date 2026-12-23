"""The reference case of the library, on the demo playlists and a disposable
collection: 17 sources, one that fails, 11 clear additions and 41 doubtful ones."""

import sqlite3
from contextlib import closing

import pytest
from demo import server as demo
from pyrekordbox.db6.registry import RekordboxAgentRegistry
from starlette.testclient import TestClient

from syncbox import api, repos
from syncbox.safety import process_guard

DISCO, RNB, SOUL = 1, 2, 3
KEYS = ("id", "status", "content_id", "staging_file_path", "tags", "missing_tags")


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


@pytest.mark.parametrize("change", ["tags", "rekordbox", "ignored", "gone"])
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
    else:
        repos.remove_source(deps.conn, DISCO)
    before = _links(collection)
    refused = _send(client, disco)
    assert (refused.status_code, refused.json()["error"]) == (409, "stale_snapshot")
    assert _links(collection) == before
    assert not list(deps.backups_root.glob("*"))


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
