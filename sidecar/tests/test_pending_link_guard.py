"""HTTP and worker behavior while a collection write awaits verification."""

import threading
from pathlib import Path
from unittest.mock import Mock

import pytest
from test_acquisition import seed_library_missing
from test_api import make_env
from test_playlist_consistency import delayed_first_read

from syncbox import __main__, api, link_imports, link_recovery, performances, repos
from syncbox.safety import backup, process_guard

RECOVER = "/api/doctor/links/recover"


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(process_guard, "is_rekordbox_running", lambda: False)
    instance = make_env(tmp_path, spotify_client=Mock())
    try:
        yield instance
    finally:
        instance.client.close()
        instance.deps.conn.close()  # A restore swaps the connection.


def interrupt(deps):
    with deps.lock:
        deps.conn.execute("INSERT INTO pending_links (id, payload) VALUES (1, '{}')")


def allow_repair(monkeypatch, status="repaired"):
    """Model the verifier's successful transaction at the API boundary."""

    def repair(conn, db_path, storage_root):
        assert conn.execute("DELETE FROM pending_links WHERE id = 1").rowcount == 1
        return status, None

    monkeypatch.setattr(link_recovery, "recover", repair)


def test_unverifiable_intent_preserves_reads_and_stops_writes(env, monkeypatch):
    interrupt(env.deps)
    monkeypatch.setattr(
        performances, "refresh", lambda *a, **k: pytest.fail("ingested history")
    )
    status = env.client.get("/api/status").json()
    assert status["link_recovery_pending"] is True
    # a journal that cannot be read is still reported
    assert (status["link_recovery"]["state"], status["link_recovery"]["kind"]) == ("pending", None)
    for path in (
        "library/tracks",
        "events",
        "doctor/backups",
        "performances",
        "performances/live",
    ):
        assert env.client.get(f"/api/{path}").status_code == 200
    assert env.client.post(RECOVER).json() == {"status": "blocked"}
    for method, path in (
        ("POST", "sources/sync"),
        ("POST", "events"),
        ("POST", "library/apply"),
        ("POST", "duplicates/resolve"),
        ("POST", "data/import"),
        ("PUT", "settings"),
        ("PATCH", "events/1"),
    ):
        response = env.client.request(method, f"/api/{path}", json={})
        assert response.status_code == 409, response.text
        assert response.json()["error"] == "link_recovery_required"
    assert link_recovery.pending(env.deps.conn)
    assert env.deps.conn.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 0


def test_paired_restore_can_replace_a_blocked_database_with_a_stale_claim(env):
    deps = env.deps
    saved = backup.create_backup(
        deps.db_path, deps.backups_root, retention=0, app_db_path=deps.app_db_path
    )
    deps.conn.execute(
        "INSERT INTO acquisition_jobs (scope, ref, title, status) "
        "VALUES ('library', '1', 'Interrupted', 'running')"
    )
    interrupt(deps)
    deps.acquisition_worker = api.AcquisitionWorker(deps)
    endpoint = f"/api/doctor/backups/{saved.name}/restore"
    deps.acquisition_worker.active = True
    assert env.client.post(endpoint).status_code == 409
    deps.acquisition_worker.active = False
    result = env.client.post(endpoint)
    assert result.status_code == 200, result.text
    assert "link_recovery_pending" not in env.client.get("/api/status").json()
    assert "link_recovery" not in env.client.get("/api/status").json()
    assert env.client.post(RECOVER).json() == {"status": "clean"}
    assert env.client.post("/api/events", json={"name": "Restored"}).status_code == 201
    # Undoing the restore brings back the old intent, including its guard.
    previous = result.json()["pre_restore_snapshot"]
    assert env.client.post(f"/api/doctor/backups/{previous}/restore").status_code == 200
    assert env.client.post("/api/events", json={"name": "Blocked"}).status_code == 409


def test_read_only_event_preview_does_not_authorize_execution(env):
    event = env.client.post("/api/events", json={"name": "Preview"}).json()
    track = env.client.post(
        f"/api/events/{event['id']}/tracks",
        json={"title": "Offline", "artist": "Artist"},
    ).json()
    interrupt(env.deps)
    endpoint = f"/api/events/{event['id']}/tracks/remove"
    body = {"track_ids": [track["id"]]}
    preview = env.client.post(endpoint, json=body)
    assert preview.status_code == 200, preview.text
    result = env.client.post(
        endpoint, json={**body, "dry_run": False, "plan": preview.json()}
    )
    assert result.status_code == 409
    assert result.json()["error"] == "link_recovery_required"


def test_first_interruption_reports_the_pending_write_without_replaying_it(
    env, monkeypatch
):
    def apply(*args, **kwargs):
        interrupt(env.deps)
        raise OSError("the collection writer failed after staging the links")

    monkeypatch.setattr(api.library_service, "apply_to_rekordbox", apply)
    monkeypatch.setattr(api, "_reviewed_library_ids", lambda *args: [1])
    result = env.client.post("/api/library/apply", json={})
    assert result.status_code == 409
    assert result.json()["error"] == "link_recovery_required"
    assert link_recovery.pending(env.conn)


def test_unexpected_verification_error_leaves_doctor_reachable(env, monkeypatch):
    interrupt(env.deps)
    monkeypatch.setattr(
        link_recovery, "recover", Mock(side_effect=RuntimeError("read failed"))
    )
    assert env.client.post(RECOVER).json() == {"status": "blocked"}
    assert env.client.post("/api/events", json={"name": "Blocked"}).status_code == 409
    assert env.client.get("/api/doctor/backups").status_code == 200
    assert link_recovery.pending(env.conn)


def test_startup_attempts_repair_before_workers_and_still_serves_reads(
    env, monkeypatch
):
    deps = env.deps
    interrupt(deps)
    order = []

    def recover(*args):
        order.append("recover")
        return "blocked", "unreadable"

    async def serve(*args, **kwargs):
        assert env.client.get("/api/status").json()["link_recovery_pending"]
        order.append("serve")

    monkeypatch.setattr(link_recovery, "recover", recover)
    monkeypatch.setattr(__main__.server, "serve", serve)
    for worker in (api.AcquisitionWorker, api.LinkImportWorker):
        monkeypatch.setattr(worker, "start", lambda self: order.append("worker"))
    monkeypatch.setattr(api, "start_filling_covers", lambda deps: order.append("covers"))
    env.app.state.secrets = Mock()
    deps.oauth_listener = Mock()
    assert __main__._serve(env.app, Mock()) == 0
    assert order == ["recover", "worker", "worker", "covers", "serve"]


def test_write_retries_a_verifiable_operation_before_proceeding(env, monkeypatch):
    interrupt(env.deps)
    allow_repair(monkeypatch, "uncommitted")
    assert env.client.post("/api/events", json={"name": "Recovered"}).status_code == 201
    assert not link_recovery.pending(env.conn)
    assert env.cache.invalidated == 1
    assert env.client.post(RECOVER).json() == {"status": "clean"}


@pytest.mark.parametrize("repair", [True, False])
def test_late_provider_results_cannot_cross_the_recovery_boundary(
    env, monkeypatch, repair
):
    repos.add_source(env.conn, "A" * 22)
    with delayed_first_read(env, "/api/sources/sync", "old") as request:
        interrupt(env.deps)
        if repair:
            allow_repair(monkeypatch)
            assert env.client.post(RECOVER).json() == {"status": "repaired"}
    assert request.result().status_code == 409
    assert not repos.list_tracks(env.conn)
    assert not repos.list_sync_runs(env.conn, 1)


def test_pending_links_interrupt_an_event_import_before_it_creates_files(env):
    body = {"name": "Interrupted", "spotify_playlist_id": "A" * 22}
    with delayed_first_read(env, "/api/events", "old", body) as request:
        interrupt(env.deps)
    assert request.result().json()["error"] == "link_recovery_required"
    assert env.client.get("/api/events").json() == {"events": []}
    assert not list(env.storage.iterdir())


def test_late_performance_metadata_keeps_the_local_history_unchanged(env, monkeypatch):
    track = "A" * 22
    performances.ingest(
        env.conn,
        [
            {
                "uuid": "play",
                "rb_history_id": "1",
                "rb_history_name": "Set",
                "content_id": "42",
                "track_no": 1,
                "title": None,
                "artist": None,
                "spotify_track_id": track,
                "played_at": "2026-09-08 00:00:00",
            }
        ],
    )

    answered = threading.Event()

    def resolve(ids, client, **kwargs):
        assert answered.wait(5), "the sets are answered before Spotify is"
        kwargs["on_attempt"](track)
        interrupt(env.deps)
        return {track: {"title": "Late response", "artist": "Artist"}}

    monkeypatch.setattr(performances, "refresh", lambda *a, **k: {"ingested": 0})
    monkeypatch.setattr(performances, "resolve_track_meta", resolve)
    assert env.client.get("/api/performances").json()["ingested"] == 0
    answered.set()
    with env.deps.performance_metadata_lock:
        pass
    assert link_recovery.pending(env.conn)
    row = env.conn.execute(
        "SELECT title, spotify_metadata_attempts FROM plays"
    ).fetchone()
    assert tuple(row) == (None, 0)


def run_once(worker):
    """Run a deterministic single iteration without spawning a thread."""
    worker._stop = Mock()
    at_loop_boundary = iter((False, True))
    # An acquisition can also query cancellation while processing its job.
    worker._stop.is_set.side_effect = lambda: (
        not getattr(worker, "active", False) and next(at_loop_boundary)
    )
    worker._run()


@pytest.mark.parametrize("failure", [False, True])
def test_download_results_wait_for_recovery_and_resume(env, monkeypatch, failure):
    deps = env.deps
    deps.secrets = Mock()
    monkeypatch.setattr(api, "_require_acquisition_ready", lambda *a, **k: None)
    track = seed_library_missing(env.conn)
    job = api._queue_acquisition_job(deps, {"scope": "library", "row_id": track["id"]})
    worker = deps.acquisition_worker = api.AcquisitionWorker(deps)

    def download(data, arl, isrc, work, **_):
        if not resumed:
            interrupt(deps)
            if failure:
                raise OSError("interrupted")
        output = Path(work) / "download.mp3"
        output.write_bytes(b"synthetic audio")
        return {"output_path": str(output)}

    deps.acquisition_runner = download
    try:
        resumed = False
        run_once(worker)
        assert link_recovery.pending(env.conn)
        assert repos.get_track(env.conn, track["id"])["status"] == "missing"
        assert not list(env.storage.rglob("download.mp3"))
        run_once(worker)
        assert api._job_row(env.conn, job["id"])["status"] == "running"
        allow_repair(monkeypatch)
        assert env.client.post(RECOVER).json() == {"status": "repaired"}
        resumed = True
        run_once(worker)
        assert api._job_row(env.conn, job["id"])["status"] == "downloaded"
        assert repos.get_track(env.conn, track["id"])["status"] == "ready"
    finally:
        worker.stop()


def test_metadata_worker_defers_claims_and_late_results_until_recovery(
    env, monkeypatch
):
    deps = env.deps
    event = env.client.post("/api/events", json={"name": "Test"}).json()
    url = "https://www.deezer.com/track/101"
    row = link_imports.start(env.conn, event["id"], url, "request_123")
    worker = deps.link_import_worker = api.LinkImportWorker(deps)

    def resolve(*args, **kwargs):
        if not resumed:
            interrupt(deps)
        return {
            "provider": "deezer",
            "url": url,
            "entries": [
                {"item_id": "101", "url": url, "title": "Track", "available": True}
            ],
        }

    deps.link_resolver = resolve
    try:
        resumed = False
        run_once(worker)
        assert link_recovery.pending(env.conn)
        assert (
            link_imports.get(env.conn, event["id"], row["id"])["state"] == "resolving"
        )
        pending_worker = api.LinkImportWorker(deps)
        run_once(pending_worker)
        assert pending_worker._conn is None
        allow_repair(monkeypatch)
        assert env.client.post(RECOVER).json() == {"status": "repaired"}
        resumed = True
        run_once(worker)
        assert link_imports.get(env.conn, event["id"], row["id"])["state"] == "ready"
    finally:
        worker.stop()


def test_the_accounts_leave_this_mac_even_with_a_write_unsettled(env):
    """The rows the verification needs stay: the tokens are what cannot wait."""
    deps = env.deps
    deps.spotify_auth, deps.oauth_listener, deps.secrets = Mock(), None, Mock()
    deps.secrets.get.return_value = None
    repos.add_source(env.conn, "A" * 22)
    repos.replace_source_tracks(env.conn, 1, [
        {"spotify_track_id": "t", "title": "T", "status": "matched", "cover_url": "https://i.scdn.co/image/t"}])
    interrupt(deps)
    result = env.client.delete("/api/spotify/session")
    assert result.status_code == 200 and result.json()["playlists_kept"] is True
    deps.spotify_auth.disconnect.assert_called_once_with()
    assert repos.list_sources(env.conn) and link_recovery.pending(env.conn)
    # the verification never reads the artwork: it goes at once
    assert [t["cover_url"] for t in repos.list_source_tracks(env.conn, 1)] == [None]
    assert env.client.delete("/api/acquisition/deezer/arl").status_code == 200
    deps.secrets.delete.assert_called_once()

