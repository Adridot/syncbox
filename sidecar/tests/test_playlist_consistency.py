"""Playlist sync and event imports with isolated provider responses and SQLite."""

import hashlib
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from threading import Event
from types import SimpleNamespace

import pytest
from starlette.testclient import TestClient
from test_api import make_env
from test_library_service import item, playlist_payload

from syncbox import api, missing_service, provider_http, repos, spotify


def playlist(label):
    return playlist_payload(
        [item(label, f"Song {label}", "Artist")],
        snapshot=f"v-{label}",
        name=f"Playlist {label}",
    )


@pytest.fixture
def env(tmp_path):
    test_env = make_env(
        tmp_path,
        spotify_client=SimpleNamespace(get=lambda url: playlist(url[-1])),
        spotify_auth=SimpleNamespace(disconnect=lambda: None),
    )
    try:
        yield test_env
    finally:
        test_env.client.close()
        test_env.conn.close()


@contextmanager
def delayed_first_read(env, endpoint, label, body=None):
    """Block only the first provider response while other requests complete."""
    started, release = Event(), Event()

    def get(url):
        if started.is_set():
            return playlist("new")
        started.set()
        assert release.wait(timeout=10), "Test timed out waiting for release"
        return playlist(label)

    env.deps.spotify_client.get = get
    with ThreadPoolExecutor(max_workers=1) as pool, TestClient(env.app, base_url="http://127.0.0.1") as client:
        request = pool.submit(client.post, endpoint, json=body)
        try:
            assert started.wait(timeout=5), "The first provider read never started"
            yield request
        finally:
            release.set()
            response = request.result(timeout=10)
            assert response.status_code in (200, 404, 409), response.text


@pytest.mark.parametrize("new_playlist", ["A", "B"])
def test_unfollowing_while_syncing_never_populates_a_reused_id(env, new_playlist):
    repos.add_source(env.conn, "A" * 22, name="A", tags=["A"])
    with delayed_first_read(env, "/api/sources/sync", "A"):
        assert env.client.delete("/api/sources/1").status_code == 200
        created = env.client.post(
            "/api/sources",
            json={"spotify_playlist_id": new_playlist * 22, "name": "B", "tags": ["B"]},
        )
        assert created.status_code == 201
    b = repos.get_source(env.conn, created.json()["id"])
    assert b["name"] == "B" and b["snapshot_id"] is None, b
    assert repos.list_source_tracks(env.conn, b["id"]) == []


def test_slow_global_sync_does_not_overwrite_newer_individual_sync(env):
    repos.add_source(env.conn, "A" * 22)
    with delayed_first_read(env, "/api/sources/sync", "old"):
        fast = env.client.post("/api/sources/1/sync")
        assert fast.status_code == 200 and fast.json()["snapshot_id"] == "v-new"
    assert repos.get_source(env.conn, 1)["snapshot_id"] == "v-new"
    assert [
        row["spotify_track_id"]
        for row in repos.list_tracks(env.conn)
        if row["status"] != "removed_from_source"
    ] == ["new"]


def test_superseded_source_waiting_its_turn_is_skipped(env):
    for label in "AB":
        repos.add_source(env.conn, label * 22)
    with delayed_first_read(env, "/api/sources/sync", "A") as slow:
        assert env.client.post("/api/sources/2/sync").status_code == 200
    result = slow.result().json()
    assert result["summary"]["status"] == "partial"
    assert result["summary"]["synced"] == 1
    assert len(repos.list_sync_runs(env.conn, 2)) == 1


def test_new_account_cancels_the_entire_batch(env):
    for label in "AB":
        repos.add_source(env.conn, label * 22)
    with delayed_first_read(env, "/api/sources/sync", "old") as slow:
        env.deps.spotify_auth.session_generation = 1
    assert slow.result().status_code == 409
    assert slow.result().json()["summary"]["not_attempted"] == 1
    assert repos.list_tracks(env.conn) == []


def test_disconnect_cancels_event_creation(env):
    body = {"name": "Test", "spotify_playlist_id": "A" * 22}
    with delayed_first_read(env, "/api/events", "A", body) as creation:
        assert env.client.delete("/api/spotify/session").status_code == 200
    assert creation.result().status_code == 409
    assert env.client.get("/api/events").json()["events"] == []


def test_slow_event_refresh_cannot_undo_a_later_one(env):
    body = {"name": "Test", "spotify_playlist_id": "A" * 22}
    assert env.client.post("/api/events", json=body).status_code == 201
    with delayed_first_read(env, "/api/events/1/refresh", "old") as slow:
        assert env.client.post("/api/events/1/refresh").status_code == 200
    assert slow.result().status_code == 409
    tracks = env.client.get("/api/events/1").json()["tracks"]
    assert [t["spotify_track_id"] for t in tracks if t["status"] == "missing"] == [
        "new"
    ]


def test_disconnect_wins_over_in_flight_event_refresh(env):
    response = env.client.post(
        "/api/events", json={"name": "Test", "spotify_playlist_id": "A" * 22}
    )
    assert response.status_code == 201
    with delayed_first_read(env, "/api/events/1/refresh", "A"):
        result = env.client.delete("/api/spotify/session")
        assert result.status_code == 200 and result.json()["disconnected"]
    tracks = env.client.get("/api/events/1").json()["tracks"]
    assert len(tracks) == 1
    assert tracks[0]["spotify_track_id"] is None and tracks[0]["source_url"] is None
    assert tracks[0]["status"] == "missing"


@pytest.mark.parametrize("failure", ["404", "offline", "quota"])
def test_partial_sync_returns_an_honest_per_source_summary(env, failure):
    for key in "ABC":
        repos.add_source(env.conn, key * 22, name=key)
    calls = []

    def get(url):
        calls.append(url[-1])
        if url.endswith("B" * 22):
            if failure == "offline":
                raise provider_http.Unreachable("offline")
            if failure == "quota":
                raise spotify.SpotifyApiError(429, "quota exhausted", "QUOTA_EXCEEDED")
            raise spotify.SpotifyApiError(404, "playlist unavailable")
        return playlist(url[-1])

    completed = []

    async def record(event, data):
        if event == "job.done":
            completed.append(data)

    env.deps.spotify_client.get = get
    env.deps.bus.publish = record
    response = env.client.post("/api/sources/sync")
    # A transport failure may interrupt the batch, but the result must
    # distinguish committed, failed and unattempted sources for recovery.
    assert response.status_code == 200
    results = response.json()["results"]
    assert {row["source_id"] for row in results} == {1, 2, 3}, response.text
    assert any(row["source_id"] == 2 and row.get("error") for row in results)
    assert calls == list("ABC" if failure == "404" else "AB")
    assert results[2]["outcome"] == ("changed" if failure == "404" else "not_attempted")
    synced = [s for s in repos.list_sources(env.conn) if s["status"] == "synced"]
    summary = response.json()["summary"]
    assert summary["status"] == "partial" and summary["failed"] == 1
    assert summary["synced"] == len(synced)
    assert summary.items() <= completed[-1].items()


def test_unchanged_sources_are_counted_as_successes(env):
    repos.add_source(env.conn, "A" * 22)
    assert env.client.post("/api/sources/sync").status_code == 200
    result = env.client.post("/api/sources/sync").json()
    assert result["results"][0]["outcome"] == "unchanged"
    assert result["summary"] == {
        "status": "completed",
        "total": 1,
        "synced": 1,
        "changed": 0,
        "unchanged": 1,
        "failed": 0,
        "not_attempted": 0,
    }


def test_source_rows_snapshot_and_history_commit_together(env):
    repos.add_source(env.conn, "A" * 22, name="Original")
    repos.replace_source_tracks(
        env.conn,
        1,
        [
            {
                "spotify_track_id": "A",
                "status": "ready",
                "staging_file_path": str(env.storage / "gone.mp3"),
            }
        ],
    )
    before = repos.list_tracks(env.conn)
    env.conn.execute(
        """CREATE TEMP TRIGGER simulate_history_failure BEFORE INSERT ON sync_runs
           BEGIN SELECT RAISE(ABORT, 'simulated failure'); END"""
    )
    response = env.client.post("/api/sources/1/sync")
    assert response.status_code >= 400
    assert repos.get_source(env.conn, 1)["snapshot_id"] is None
    assert repos.list_tracks(env.conn) == before
    assert not env.conn.in_transaction


@pytest.mark.parametrize("failure", ["truncated", "loop", "offset"])
def test_incomplete_pages_never_replace_a_known_playlist(env, failure):
    repos.add_source(env.conn, "A" * 22)
    assert env.client.post("/api/sources/1/sync").status_code == 200
    before = repos.list_tracks(env.conn)
    page = playlist("new")
    page["items"]["total"] = 2
    if failure != "truncated":
        page["items"]["next"] = "page-2"

    seen = set()

    def read(path):
        assert path not in seen, "a repeated page should be rejected before fetching it"
        seen.add(path)
        if path == "page-2":
            return {
                "items": [],
                "offset": 1 if failure == "loop" else 9,
                "next": "page-2",
            }
        return page

    env.deps.spotify_client.get = read
    assert env.client.post("/api/sources/1/sync").status_code == 409
    assert repos.list_tracks(env.conn) == before
    assert repos.get_source(env.conn, 1)["snapshot_id"] == "v-A"
    assert len(repos.list_sync_runs(env.conn, 1)) == 1


def test_sync_preserves_a_manual_file_choice_even_if_the_file_changes(env):
    repos.add_source(env.conn, "A" * 22)
    assert env.client.post("/api/sources/1/sync").status_code == 200
    chosen = env.storage / "selected.wav"
    chosen.write_bytes(b"first recording")
    digest = hashlib.sha256(chosen.read_bytes()).hexdigest()
    missing_service.set_missing_status(
        env.conn, "library", 1, "relinked", path=chosen, sha256=digest
    )
    env.cache.rows = [
        {
            "content_id": "alternative",
            "title": "Song A",
            "artist": "Artist",
            "duration_ms": 200_000,
            "tags": [],
        }
    ]
    assert env.client.post("/api/sources/1/sync").status_code == 200
    assert repos.get_track(env.conn, 1)["status"] == "ready"
    chosen.write_bytes(b"second recording")
    for snapshot in ("v-A", "v-B"):
        page = playlist_payload([item("A", "Renamed", "Artist")])
        env.deps.spotify_client.get = lambda _, snapshot=snapshot, page=page: {
            **page,
            "snapshot_id": snapshot,
            "name": "Changed playlist",
        }
        assert env.client.post("/api/sources/1/sync").status_code == 200
        row = repos.get_track(env.conn, 1)
        assert row["status"] == "missing" and row["content_id"] is None
        assert row["match_method"] == "manual" and row["confidence"] is None
        assert row["staging_file_path"] is None
        assert row["selected_local_path"] == str(chosen)
        assert row["selected_local_sha256"] == digest
    assert row["title"] == "Renamed"  # the changed row went through the upsert


def test_rejected_event_track_rolls_back_the_whole_refresh(env):
    body = {"name": "Test", "spotify_playlist_id": "A" * 22}
    assert env.client.post("/api/events", json=body).status_code == 201
    before = env.client.get("/api/events/1").json()["tracks"]
    env.conn.execute(
        """CREATE TEMP TRIGGER fail_addition BEFORE INSERT ON event_tracks
           BEGIN SELECT RAISE(ABORT, 'simulated failure'); END"""
    )
    env.deps.spotify_client.get = lambda _: playlist("B")
    assert env.client.post("/api/events/1/refresh").status_code == 500
    assert env.client.get("/api/events/1").json()["tracks"] == before
    assert not env.conn.in_transaction


def test_absent_link_is_distinct_from_confirmed_tags(env):
    repos.add_source(env.conn, "A" * 22, tags=["House"])
    repos.replace_source_tracks(
        env.conn,
        1,
        [
            {
                "spotify_track_id": "x",
                "content_id": "123",
                "status": "matched",
                "tags": ["House"],
            }
        ],
    )
    env.cache.rows = [{"content_id": "123", "tags": ["House"]}]
    confirmed = env.client.get("/api/library/tracks").json()["tracks"][0]
    env.cache.rows = []
    absent = env.client.get("/api/library/tracks").json()["tracks"][0]
    assert confirmed["tag_status"] == "checked"
    assert absent["tag_status"] == "missing_link"

    def unreadable(_):
        raise OSError("Temporary failure")

    env.cache.get = unreadable
    unavailable = env.client.get("/api/library/tracks").json()["tracks"][0]
    assert unavailable["tag_status"] == "unavailable"
    assert unavailable["missing_tags"] == []


def test_rejected_source_update_leaves_track_tags_unchanged(env):
    deps = env.deps
    source = repos.add_source(deps.conn, "P" * 22, name="Playlist", tags=["A"])
    repos.replace_source_tracks(
        deps.conn,
        source["id"],
        [{"spotify_track_id": "T" * 22, "status": "missing", "tags": ["A"]}],
    )
    request = SimpleNamespace(path_params={"source_id": source["id"]})
    # The source name cannot be NULL. Even an invalid multi-field request
    # must leave the entire previous state intact.
    with pytest.raises((ValueError, TypeError, sqlite3.IntegrityError)):
        api.sources_update(deps, request, {"tags": ["B"], "name": None})
    assert repos.get_source(deps.conn, source["id"])["tags"] == ["A"]
    tracks = repos.list_source_tracks(deps.conn, source["id"])
    assert tracks[0]["tags"] == ["A"]
    env.conn.execute(
        """CREATE TEMP TRIGGER fail_source_update BEFORE UPDATE ON sources
           BEGIN SELECT RAISE(ABORT, 'simulated failure'); END"""
    )
    with pytest.raises(sqlite3.IntegrityError):
        api.sources_update(deps, request, {"tags": ["B"]})
    assert repos.list_source_tracks(deps.conn, source["id"]) == tracks
    assert not env.conn.in_transaction


def test_single_track_lookup_releases_the_lock_and_respects_disconnect(env, monkeypatch):
    assert env.client.post("/api/events", json={"name": "Test"}).status_code == 201
    started, release = Event(), Event()

    def delayed(*args):
        started.set()
        assert release.wait(timeout=5)
        return {"song": {"title": "Title from previous account"}}

    monkeypatch.setattr(api, "resolve_track_meta", delayed)
    with ThreadPoolExecutor(max_workers=1) as pool, TestClient(env.app, base_url="http://127.0.0.1") as client:
        request = pool.submit(client.post, "/api/events/1/tracks", json={"spotify_track_id": "song"})
        try:
            assert started.wait(timeout=3)
            assert env.client.delete("/api/spotify/session").status_code == 200
        finally:
            release.set()
        assert request.result(timeout=3).status_code == 409
    assert env.client.get("/api/events/1").json()["tracks"] == []


def test_job_log_is_limited_to_operational_fields(env, caplog, monkeypatch):
    progress = api._Progress(env.deps.bus, "library.apply")
    monkeypatch.setattr(progress, "_publish", lambda *args: None)
    with caplog.at_level("INFO", logger=api.log.name):
        progress.publish(2, 3)
        progress.done(status="partial", failed=1, output_path="/private/recording", error="personal info")
    assert progress.job_id in caplog.text
    for field in ("status=partial", "completed=2", "total=3", "elapsed_ms=", "failed=1"):
        assert field in caplog.text
    assert "private" not in caplog.text and "personal" not in caplog.text


def _statuses(env):
    return [row["status"] for row in env.conn.execute("SELECT status FROM library_tracks ORDER BY id")]


@pytest.mark.parametrize("endpoint", ["/api/sources/sync", "/api/sources/1/sync"])
def test_no_playlist_is_read_without_the_music_folder(env, endpoint):
    """Every file would look gone, and every track be downloaded again."""
    repos.add_source(env.conn, "A" * 22, name="A", tags=["A"])
    away = env.storage.with_name("away")
    env.storage.rename(away)
    answer = env.client.post(endpoint)
    assert (answer.status_code, answer.json()["message"]) == (409, "storage_unavailable")

    # it can also leave while Spotify answers
    away.rename(env.storage)
    read = env.deps.spotify_client.get

    def leave(url):
        if env.storage.exists():
            env.storage.rename(away)
        return read(url)

    env.deps.spotify_client.get = leave
    env.client.post(endpoint)
    assert _statuses(env) == [] and repos.get_source(env.conn, 1)["snapshot_id"] is None


def test_a_file_waiting_for_its_track_survives_a_detour_of_the_playlist(env, tmp_path):
    repos.add_source(env.conn, "A" * 22, name="A", tags=["A"])
    env.client.post("/api/sources/sync").raise_for_status()
    kept = tmp_path / "mine.wav"
    kept.write_bytes(b"RIFF")
    env.conn.execute("UPDATE library_tracks SET status = 'ready', staging_file_path = ?", (str(kept),))
    env.deps.spotify_client.get = lambda url: playlist_payload([], snapshot="empty", name="A")
    env.client.post("/api/sources/sync").raise_for_status()
    assert _statuses(env) == ["removed_from_source"]
    env.deps.spotify_client.get = lambda url: playlist(url[-1])
    env.client.post("/api/sources/sync").raise_for_status()
    row = env.conn.execute("SELECT status, staging_file_path FROM library_tracks").fetchone()
    assert tuple(row) == ("ready", str(kept))
