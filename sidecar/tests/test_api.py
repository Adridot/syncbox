"""Tests for the REST API layer (api.py): route wiring over the real
services, guard-error mapping (409/423/428, never a 500), and the job
progress published on the bus (F16 real pct)."""

import json
import re
import threading
import wave
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import ClassVar

import pytest
from demo import server as demo
from starlette.testclient import TestClient

from syncbox import api, appdb, provider_http, repos, spotify
from syncbox.platform_os import PermanentDeleteConsentRequired
from syncbox.safety import backup, process_guard
from syncbox.safety.mutate import StaleSnapshotError
from syncbox.safety.process_guard import MutationBlockedError
from syncbox.secrets import SecretsStore
from syncbox.server import OAuthCallbackPortInUseError
from syncbox.spotify import ACCESS_TOKEN, REFRESH_TOKEN, SpotifyAuth

PLAYLIST_ID = "A" * 22  # valid 22-char base62 shape


class FakeCache:
    """SnapshotCache stand-in: fixed rows, fixed fingerprint, counts invalidations."""

    def __init__(self, rows=(), fingerprint=(("db", 1),)):
        self.rows = list(rows)
        self._fingerprint = fingerprint
        self.invalidated = 0

    def get(self, storage_root):
        return self.rows

    @property
    def current_fingerprint(self):
        return self._fingerprint

    def invalidate(self):
        self.invalidated += 1


class FakeOAuthListener:
    def __init__(self, error=None):
        self.error = error
        self.starts = []
        self.stops = 0

    def start(self, callback, *, oauth_lock, timeout):
        self.starts.append((callback, oauth_lock, timeout))
        if self.error is not None:
            raise self.error
        return True

    def stop(self):
        self.stops += 1


def rb_row(content_id, **over):
    row = {
        "content_id": str(content_id),
        "title": f"Track {content_id}",
        "artist": "Artist",
        "remixer": None,
        "duration_ms": 200_000,
        "isrc": None,
        "bit_rate": 320,
        "file_path": f"/music/{content_id}.mp3",
        "resolved_path": None,
        "file_missing": False,
        "ownership": "external",
        "key_name": None,
        "genre": None,
        "play_count": 0,
        "stock_date": None,
        "date_created": None,
        "date_created_order": 0,
        "rating": 0,
        "file_size": 0,
        "sample_rate": 44100,
        "bit_depth": 16,
        "file_type": 1,
        "analysed": 0,
        "cue_count": 0,
        "playlist_count": 0,
        "tags": [],
    }
    row.update(over)
    return row


def make_env(
    tmp_path,
    rows=(),
    spotify_client=None,
    spotify_auth=None,
    oauth_listener=None,
):
    conn = appdb.open_app_db(tmp_path / "app.db")
    storage = tmp_path / "storage"
    storage.mkdir(exist_ok=True)
    db_file = tmp_path / "master.db"
    if not db_file.exists():
        db_file.write_bytes(b"fake rekordbox db")
    cache = FakeCache(rows)
    deps = api.Deps(
        conn,
        cache=cache,
        spotify_client=spotify_client,
        spotify_auth=spotify_auth,
        oauth_listener=oauth_listener,
        log_path=tmp_path / "app.log",
        app_db_path=tmp_path / "app.db",
    )
    deps.settings.update(
        {"rekordbox_db_path": str(db_file), "storage_root": str(storage)}
    )
    app = api.build_app(deps)
    return SimpleNamespace(
        conn=conn,
        deps=deps,
        cache=cache,
        app=app,
        client=TestClient(app, base_url="http://127.0.0.1"),
        storage=storage,
        db_file=db_file,
    )


def seed_source(conn, tracks, tags=()):
    source = repos.add_source(conn, PLAYLIST_ID, name="PL", tags=tags)
    repos.replace_source_tracks(conn, source["id"], tracks)
    return source, repos.list_source_tracks(conn, source["id"])


# --- transport integration ---------------------------------------------------------


def test_build_app_keeps_transport_routes(tmp_path):
    env = make_env(tmp_path)
    assert env.client.get("/health").json() == {
        "ok": True,
        "service": "syncbox-sidecar",
        "protocol": 1,
    }
    # SSE and shutdown stay canonical; the REST surface lives under /api.
    assert env.client.post("/shutdown").status_code == 202


def test_db_path_expands_tilde(tmp_path):
    # Regression: a stored '~/...' path used to reach sqlite un-expanded and
    # fail with ENOENT at scan time. deps.db_path/storage_root must expand it;
    # the empty "not configured yet" sentinel must survive untouched.
    env = make_env(tmp_path)
    env.deps.settings.update({"rekordbox_db_path": "~/Library/x/master.db"})
    assert env.deps.db_path == str(Path("~/Library/x/master.db").expanduser())
    assert "~" not in env.deps.db_path
    env.deps.settings.update({"storage_root": ""})
    assert env.deps.storage_root == ""


def test_invalid_json_body_is_400_not_500(tmp_path):
    env = make_env(tmp_path)
    response = env.client.post(
        "/api/sources",
        content=b"not json",
        headers={"content-type": "application/json"},
    )
    assert response.status_code == 400
    assert response.json()["error"] == "invalid_request"


# --- sources -----------------------------------------------------------------------


def test_sources_crud(tmp_path):
    env = make_env(tmp_path)
    assert env.client.get("/api/sources").json() == {"sources": []}

    bad = env.client.post("/api/sources", json={"spotify_playlist_id": "nope"})
    assert bad.status_code == 400

    created = env.client.post(
        "/api/sources",
        json={
            "spotify_playlist_id": PLAYLIST_ID,
            "name": "Bangers",
            "tags": ["Techno"],
        },
    )
    assert created.status_code == 201
    source = created.json()
    assert source["tags"] == ["Techno"]

    dup = env.client.post("/api/sources", json={"spotify_playlist_id": PLAYLIST_ID})
    assert dup.status_code == 400

    patched = env.client.patch(
        f"/api/sources/{source['id']}", json={"name": "Renamed", "enabled": False}
    )
    assert patched.status_code == 200
    assert patched.json()["name"] == "Renamed"
    assert patched.json()["enabled"] == 0

    nothing = env.client.patch(f"/api/sources/{source['id']}", json={"status": "x"})
    assert nothing.status_code == 400  # machine-managed fields are not patchable

    removed = env.client.delete(f"/api/sources/{source['id']}")
    assert removed.status_code == 200
    assert env.client.get("/api/sources").json() == {"sources": []}
    assert env.client.delete(f"/api/sources/{source['id']}").status_code == 404


def test_library_tracks_come_from_every_source_in_one_request(tmp_path):
    env = make_env(tmp_path)
    seed_source(env.conn, [{"spotify_track_id": "t1", "title": "Alpha", "status": "missing"}])
    other = repos.add_source(env.conn, "B" * 22, name="Other")
    repos.replace_source_tracks(
        env.conn, other["id"], [{"spotify_track_id": "t1", "title": "Beta", "status": "new"}]
    )
    tracks = env.client.get("/api/library/tracks").json()["tracks"]
    assert [(t["title"], t["source_id"] == other["id"]) for t in tracks] == [
        ("Alpha", False),
        ("Beta", True),
    ]


def test_app_keeps_answering_while_spotify_is_slow(tmp_path):
    """A sync used to hold the app-wide lock for 8-15 s: every screen froze."""
    asked, release = threading.Event(), threading.Event()

    def slow_get(path):
        asked.set()
        assert release.wait(5)
        return {"snapshot_id": "s", "items": {"items": [], "next": None}}

    env = make_env(tmp_path, spotify_client=SimpleNamespace(get=slow_get))
    seed_source(env.conn, [])
    with TestClient(env.app, base_url="http://127.0.0.1") as client:
        sync = threading.Thread(target=client.post, args=("/api/sources/sync",))
        sync.start()
        try:
            assert asked.wait(5)
            assert env.deps.lock.acquire(timeout=1), "the sync holds the lock"
            env.deps.lock.release()
        finally:
            release.set()
            sync.join(5)


def test_writes_are_logged_with_their_duration_and_no_user_data(tmp_path, caplog):
    env = make_env(tmp_path)
    with caplog.at_level("INFO", logger="syncbox.api"):
        env.client.post("/api/events", json={"name": "Private Wedding", "manual": True})
        env.client.get("/api/events")
    lines = [r.getMessage() for r in caplog.records if r.name == "syncbox.api"]
    assert len(lines) == 1  # a fast read leaves nothing
    assert re.fullmatch(r"POST /api/events 201 \d+ ms", lines[0])


def test_a_refusal_is_logged_with_its_code_and_never_its_message(tmp_path, caplog):
    env = make_env(tmp_path)
    env.client.post("/api/events", json={"name": "Private Wedding", "manual": True})
    with caplog.at_level("INFO", logger="syncbox.api"):
        env.client.post("/api/events", json={"name": "Private Wedding", "manual": True})
        Path(env.deps.db_path).unlink()
        env.client.get("/api/doctor/links/review")
    lines = [r.getMessage() for r in caplog.records if r.name == "syncbox.api"]
    assert re.fullmatch(r"POST /api/events 400 \d+ ms event_name_taken", lines[0])
    # a code carried by the message says more than the class of the error
    assert re.fullmatch(r"GET /api/doctor/links/review 409 \d+ ms link_collection_unavailable", lines[1])
    assert "Private" not in caplog.text


def test_collection_summary_counts_work_and_leaves_streaming_references_out(tmp_path):
    same = {"title": "Song", "artist": "A", "isrc": "FRXXX2600001"}
    env = make_env(
        tmp_path,
        rows=[
            rb_row("1", tags=["Techno"], **same),
            rb_row("2", tags=["Techno"], **same),
            rb_row("3", title="Gone", file_missing=True, tags=["Techno"], duration_ms=90_000),
            rb_row("4", title="Untagged (feat. Guest)"),
            rb_row("5", title=None, artist=None, spotify_track_id="s" * 22),
        ],
    )
    assert env.client.get("/api/collection/summary").json() == {
        "tracks": 4, "duplicates": 1, "missing": 1, "unreachable": 0, "untagged": 1, "metadata": 1,
    }
    # exported performance playlists are made of these references: listing
    # them as junk offered to delete tracks out of those playlists
    listed = env.client.get("/api/untagged").json()["tracks"]
    assert [t["content_id"] for t in listed] == ["4"]


def test_sync_requires_spotify_connection(tmp_path):
    env = make_env(tmp_path)
    source, _ = seed_source(env.conn, [])
    response = env.client.post(f"/api/sources/{source['id']}/sync")
    assert response.status_code == 409
    assert response.json()["error"] == "spotify_not_connected"


def test_sync_one_source_end_to_end(tmp_path):
    isrc = "QWERT1212121"
    payloads = {
        f"/playlists/{PLAYLIST_ID}": {
            "snapshot_id": "snap1",
            "name": "PL fresh",
            "items": {
                "items": [
                    {
                        "item": {
                            "id": "t1",
                            "name": "Song",
                            "artists": [{"name": "A"}],
                            "duration_ms": 200_000,
                            "external_ids": {"isrc": isrc},
                            "type": "track",
                        }
                    }
                ],
                "next": None,
            },
        }
    }
    client = SimpleNamespace(get=lambda path: payloads[path])
    env = make_env(tmp_path, rows=[rb_row("42", isrc=isrc)], spotify_client=client)
    source, _ = seed_source(env.conn, [])
    response = env.client.post(f"/api/sources/{source['id']}/sync")
    assert response.status_code == 200
    body = response.json()
    assert body["skipped"] is False
    assert body["stats"]["matched"] == 1
    tracks = repos.list_source_tracks(env.conn, source["id"])
    assert tracks[0]["content_id"] == "42"
    assert repos.get_source(env.conn, source["id"])["snapshot_id"] == "snap1"


def test_apply_wrong_status_is_409(tmp_path):
    env = make_env(tmp_path)
    seed_source(
        env.conn,
        [{"spotify_track_id": "t1", "title": "X", "artist": "A", "status": "new"}],
    )
    response = env.client.post(
        "/api/library/apply", json={"review": env.client.get("/api/library/tracks").json()}
    )
    assert response.status_code == 409
    assert "matched, ready or imported" in response.json()["message"]


def test_sync_all_publishes_real_progress_on_the_bus(tmp_path, monkeypatch):
    """F16: pct derives from real work units (one per playlist), never a
    single faked 100%."""
    second_id = "B" * 22
    payload = {"snapshot_id": "s1", "name": "PL", "items": {"items": [], "next": None}}
    env = make_env(tmp_path, spotify_client=SimpleNamespace(get=lambda path: payload))
    repos.add_source(env.conn, PLAYLIST_ID)
    repos.add_source(env.conn, second_id)

    # Starlette's TestClient buffers whole responses, so the INFINITE /events
    # stream can never be consumed through it (finite SSE transport is covered
    # by test_events_endpoint_streams_sse): capture what gets published, with
    # the real publish still running so the loop wiring stays exercised.
    received = []
    real_publish = env.deps.bus.publish

    async def spying_publish(event_type, payload):
        received.append((event_type, payload))
        await real_publish(event_type, payload)

    monkeypatch.setattr(env.deps.bus, "publish", spying_publish)
    with TestClient(env.app, base_url="http://127.0.0.1") as client:
        response = client.post("/api/sources/sync")

    assert response.status_code == 200
    assert len(response.json()["results"]) == 2
    progress = [p for kind, p in received if kind == "job.progress"]
    assert [(p["kind"], p["done"], p["total"], p["pct"]) for p in progress] == [
        ("sources.sync_all", 1, 2, 50),
        ("sources.sync_all", 2, 2, 100),
    ]
    (done,) = [p for kind, p in received if kind == "job.done"]
    assert {p["job"] for p in progress} == {done["job"]}


@pytest.mark.parametrize(
    ("failure", "status", "code"),
    [
        (provider_http.Unreachable("no route to host"), 502, "provider_unreachable"),
        (AssertionError("a bug"), 500, "internal_error"),
    ],
)
def test_the_webview_can_read_why_a_request_failed(tmp_path, failure, status, code):
    """Without CORS headers the UI could only say that the engine is down."""

    def get(path):
        raise failure

    env = make_env(tmp_path, spotify_client=SimpleNamespace(get=get))
    repos.add_source(env.conn, PLAYLIST_ID)

    response = env.client.post(
        "/api/sources/sync", headers={"origin": "tauri://localhost"}
    )
    assert (response.status_code, response.json()["error"]) == (status, code)
    assert response.headers["access-control-allow-origin"] == "tauri://localhost"


# --- library tracks ----------------------------------------------------------------


def test_ignore_restore_is_d22(tmp_path):
    env = make_env(tmp_path)
    _source, tracks = seed_source(
        env.conn,
        [{"spotify_track_id": "t1", "title": "X", "artist": "A", "status": "matched"}],
    )
    track_id = tracks[0]["id"]
    ignored = env.client.post(f"/api/library/tracks/{track_id}/ignore").json()
    assert ignored["status"] == "ignored"
    assert ignored["prior_status"] == "matched"
    restored = env.client.post(f"/api/library/tracks/{track_id}/restore").json()
    assert restored["status"] == "matched"  # never 'new' (D22)
    assert restored["prior_status"] is None
    # No prior status left: a second restore is a clean 400, not a 500.
    assert env.client.post(f"/api/library/tracks/{track_id}/restore").status_code == 400


def test_bulk_tag_delta_d16(tmp_path):
    env = make_env(tmp_path)
    _source, tracks = seed_source(
        env.conn,
        [
            {
                "spotify_track_id": "t1",
                "title": "X",
                "artist": "A",
                "status": "matched",
                "tags": ["A", "B"],
            }
        ],
    )
    response = env.client.post(
        "/api/library/tracks/tags",
        json={"track_ids": [tracks[0]["id"]], "add": ["C", "A"], "remove": ["B"]},
    )
    assert response.status_code == 200
    # Delta semantics: B removed, C added, A kept ONCE - never a union overwrite.
    assert response.json()["tracks"][0]["tags"] == ["A", "C"]
    empty = env.client.post(
        "/api/library/tracks/tags", json={"track_ids": [tracks[0]["id"]]}
    )
    assert empty.status_code == 400


# --- events ------------------------------------------------------------------------


def test_events_list_counts_the_tracks_of_each_event_by_status(tmp_path):
    """The list screen says what is left in each event without its tracks."""
    env = make_env(tmp_path)
    event = env.client.post("/api/events", json={"name": "Delta Gig"}).json()
    env.client.post(f"/api/events/{event['id']}/tracks", json={"title": "Before"})
    env.conn.execute(
        "UPDATE events SET status = 'applied' WHERE id = ?", (event["id"],)
    )
    added = env.client.post(
        f"/api/events/{event['id']}/tracks", json={"title": "After"}
    ).json()
    env.conn.execute(
        "UPDATE event_tracks SET status = 'acquisition_failed' WHERE id = ?",
        (added["id"],),
    )

    listing = env.client.get("/api/events").json()["events"]
    assert listing[0]["counts"] == {"missing": 1, "acquisition_failed": 1}


def test_user_settles_which_version_an_ambiguous_event_track_is(tmp_path):
    """Two equal collection entries used to leave the track ambiguous for good:
    out of the playlist, with nothing to click. The answer must also survive
    the automatic re-match that runs every time the event opens."""
    env = make_env(
        tmp_path,
        rows=[rb_row("1", title="Love Tonight", artist="Shouse"),
              rb_row("2", title="Love Tonight", artist="Shouse")],
    )
    event = env.client.post("/api/events", json={"name": "Gig"}).json()
    track = env.client.post(
        f"/api/events/{event['id']}/tracks",
        json={"title": "Love Tonight", "artist": "Shouse"},
    ).json()
    assert track["status"] == "ambiguous"
    base = f"/api/events/{event['id']}/tracks/{track['id']}"
    offered = env.client.get(f"{base}/candidates").json()["candidates"]
    assert {c["content_id"] for c in offered} == {"1", "2"}

    def rematched():
        rows = env.client.post(f"/api/events/{event['id']}/match").json()["tracks"]
        return rows[0]["status"], rows[0]["content_id"]

    picked = env.client.post(f"{base}/match", json={"content_id": "2"}).json()
    assert (picked["status"], picked["content_id"]) == ("matched", "2")
    assert rematched() == ("matched", "2")

    # "none of these": missing, so the download and purchase paths open up
    assert env.client.post(f"{base}/match", json={"content_id": None}).json()["status"] == "missing"
    assert rematched() == ("missing", None)

    assert env.client.post(f"{base}/match", json={"content_id": "404"}).status_code == 404
    assert env.client.post(f"{base}/match", json={}).status_code == 400


def test_performance_accepts_a_typed_gig_date(tmp_path):
    env = make_env(tmp_path)
    performance = env.conn.execute(
        "INSERT INTO performances (anchor_uuid, started_at, ended_at, track_count)"
        " VALUES ('a', '2026-10-13 09:00:00', '2026-10-13 09:00:00', 40)"
    ).lastrowid
    path = f"/api/performances/{performance}"
    assert env.client.patch(path, json={"played_on": "2026-10-10"}).json()["played_on"] == "2026-10-10"
    assert env.client.patch(path, json={"played_on": "10/10/2026"}).status_code == 400
    assert env.client.patch(path, json={"played_on": None}).json()["played_on"] is None


def test_source_tags_are_editable_and_the_list_says_when_it_last_synced(tmp_path):
    env = make_env(tmp_path)
    source, _ = seed_source(
        env.conn,
        [{"spotify_track_id": "t1", "title": "X", "artist": "A", "status": "matched"}],
        tags=["Old"],
    )
    assert env.client.get("/api/sources").json()["sources"][0]["last_synced_at"] is None
    updated = env.client.patch(f"/api/sources/{source['id']}", json={"tags": ["New"]})
    assert updated.status_code == 200
    env.conn.execute(
        "INSERT INTO sync_runs (source_id, started_at, finished_at)"
        " VALUES (?, '2026-10-01T10:00:00', '2026-10-01T10:00:04')",
        (source["id"],),
    )
    listed = env.client.get("/api/sources").json()["sources"][0]
    assert listed["tags"] == ["New"]
    assert listed["last_synced_at"] == "2026-10-01T10:00:04"


def test_event_create_add_manual_track_and_detail(tmp_path, monkeypatch):
    env = make_env(tmp_path)
    created = env.client.post("/api/events", json={"name": "Wedding Bash"})
    assert created.status_code == 201
    event = created.json()
    assert event["slug"] == "wedding-bash"
    assert (env.storage / "_syncbox" / "events" / "wedding-bash").is_dir()

    track = env.client.post(
        f"/api/events/{event['id']}/tracks", json={"title": "Song", "artist": "A"}
    )
    assert track.status_code == 201
    assert track.json()["status"] == "missing"

    # Spotify-link addition without a connected client: the shared resolver
    # falls back to the anonymous oEmbed title instead of a 409.
    monkeypatch.setattr(
        spotify,
        "_default_transport",
        lambda url, data=None, headers=None, method="GET": (
            200,
            {},
            b'{"title": "Anonymous Title"}',
        ),
    )
    no_client = env.client.post(
        f"/api/events/{event['id']}/tracks", json={"spotify_track_id": "x1"}
    )
    assert no_client.status_code == 201
    assert no_client.json()["title"] == "Anonymous Title"
    assert no_client.json()["artist"] is None  # oEmbed has no artist field

    detail = env.client.get(f"/api/events/{event['id']}").json()
    assert len(detail["tracks"]) == 2


def test_event_add_track_via_spotify_metadata_d20(tmp_path):
    payloads = {
        "/tracks/x1": {
                    "id": "x1",
                    "name": "Linked",
                    "artists": [{"name": "B"}],
                    "duration_ms": 111_000,
                    # D20: barcode must NEVER be used as an ISRC stand-in.
                    "external_ids": {"barcode": "0000", "isrc": "GBXXX7654321"},
        }
    }
    env = make_env(tmp_path, spotify_client=SimpleNamespace(get=lambda p: payloads[p]))
    event = env.client.post("/api/events", json={"name": "Gig"}).json()
    track = env.client.post(
        f"/api/events/{event['id']}/tracks", json={"spotify_track_id": "x1"}
    ).json()
    assert (track["title"], track["artist"]) == ("Linked", "B")
    assert track["isrc"] == "GBXXX7654321"


def test_event_rename_only_while_pending(tmp_path):
    env = make_env(tmp_path)
    event = env.client.post("/api/events", json={"name": "Old"}).json()
    renamed = env.client.patch(f"/api/events/{event['id']}", json={"name": "New"})
    assert renamed.status_code == 200
    assert renamed.json()["name"] == "New"
    assert renamed.json()["default_tag"] == "New"  # moves with the name pre-apply

    env.conn.execute(
        "UPDATE events SET status = 'applied' WHERE id = ?", (event["id"],)
    )
    blocked = env.client.patch(f"/api/events/{event['id']}", json={"name": "Nope"})
    assert blocked.status_code == 409


def test_event_add_track_auto_matches_without_a_button(tmp_path):
    """Matching is 100% automatic (owner decision 07/07, no button): a track
    added against a matching rb_row comes back already 'matched' — no /match
    call needed. /match stays idempotent for the RB-collection-changed net."""
    env = make_env(tmp_path, rows=[rb_row("7", title="Song", artist="A")])
    event = env.client.post("/api/events", json={"name": "Gig"}).json()
    added = env.client.post(
        f"/api/events/{event['id']}/tracks", json={"title": "Song", "artist": "A"}
    ).json()
    # auto-matched ON ADD, in the response, before any /match
    assert added["status"] == "matched"
    assert added["content_id"] == "7"
    # persisted (autocommit): a fresh GET sees it too
    tracks = env.client.get(f"/api/events/{event['id']}").json()["tracks"]
    assert tracks[0]["status"] == "matched"
    # claim also re-matches any still-missing row (no button anywhere)
    assert env.client.post(f"/api/events/{event['id']}/claim").json() == {"claimed": []}


# --- staged-file adoption (event-staged-file-adoption) ------------------------------


def drop_file(event, name):
    """A file the user drops into the event's audio/ staging folder."""
    path = Path(event["staging_dir"]) / "audio" / name
    path.write_bytes(b"fake audio")
    return path


def tag_file(monkeypatch, **tags):
    """Make every dropped file read back with these tags (audio_metadata)."""
    tagged = SimpleNamespace(info=None, tags={k: [v] for k, v in tags.items()})
    monkeypatch.setattr("syncbox.rb_write.MutagenFile", lambda *a, **k: tagged)


def test_event_claim_adopts_a_file_absent_from_the_collection(tmp_path):
    """claim -> adopt -> match -> claim: nothing in the collection matches,
    so the adopted row claims the very file it was born from."""
    env = make_env(tmp_path)
    event = env.client.post("/api/events", json={"name": "Jo Helo"}).json()
    dropped = drop_file(event, "Paolo Conte - Via Con Me.mp3")

    claimed = env.client.post(f"/api/events/{event['id']}/claim").json()["claimed"]

    assert len(claimed) == 1
    assert claimed[0]["status"] == "ready"
    assert claimed[0]["staging_file_path"] == str(dropped)
    # tagless file: the COMPLETE name is the title, artist left unset
    assert claimed[0]["title"] == "Paolo Conte - Via Con Me.mp3"
    assert claimed[0]["artist"] is None
    assert claimed[0]["spotify_track_id"] is None
    assert (claimed[0]["adopted"], claimed[0]["duplicates_collection"]) == (True, False)
    tracks = env.client.get(f"/api/events/{event['id']}").json()["tracks"]
    assert len(tracks) == 1 and tracks[0]["adopted"] is True


def test_event_claim_reports_a_dropped_file_already_in_the_collection(
    tmp_path, monkeypatch
):
    env = make_env(
        tmp_path,
        rows=[
            rb_row("7", title="Via Con Me", artist="Paolo Conte", isrc="ITAAA0000001")
        ],
    )

    tag_file(
        monkeypatch, title="Via Con Me", artist="Paolo Conte", isrc="ITAAA0000001"
    )
    event = env.client.post("/api/events", json={"name": "Jo Helo"}).json()
    dropped = drop_file(event, "via-con-me.mp3")

    claimed = env.client.post(f"/api/events/{event['id']}/claim").json()["claimed"]
    track = env.client.get(f"/api/events/{event['id']}").json()["tracks"][0]

    # 'matched' is the branch that TAGS the existing content at apply; only a
    # 'ready' row would add_content a second copy of music the user has.
    assert [(t["id"], t["status"]) for t in claimed] == [(track["id"], "matched")]
    assert (track["status"], track["content_id"]) == ("matched", "7")
    assert track["duplicates_collection"] is True
    # the matched row keeps the staged path, so a second claim adopts nothing
    assert env.client.post(f"/api/events/{event['id']}/claim").json() == {"claimed": []}
    tracks = env.client.get(f"/api/events/{event['id']}").json()["tracks"]
    assert len(tracks) == 1 and tracks[0]["staging_file_path"] == str(dropped)
    # its row still answers for the file: it is not one the list forgot
    assert env.client.get(f"/api/events/{event['id']}/unlisted").json() == {"unlisted": []}


def test_event_claim_lets_an_existing_track_win_over_adoption(tmp_path):
    """The first claim runs BEFORE adoption: a file a track was waiting for
    is consumed by that track, never adopted as a near-duplicate."""
    env = make_env(tmp_path)
    event = env.client.post("/api/events", json={"name": "Gig"}).json()
    env.client.post(
        f"/api/events/{event['id']}/tracks",
        json={"title": "Recovered Song", "artist": "Artist"},
    )
    dropped = drop_file(event, "Artist - Recovered Song.mp3")

    env.client.post(f"/api/events/{event['id']}/claim")

    tracks = env.client.get(f"/api/events/{event['id']}").json()["tracks"]
    assert len(tracks) == 1  # claimed, not adopted alongside
    assert tracks[0]["status"] == "ready"
    assert tracks[0]["staging_file_path"] == str(dropped)


def test_event_claim_adopts_while_rekordbox_is_open(tmp_path, monkeypatch):
    """Claim never calls _require_rekordbox nor mutate(): it reads the
    snapshot and writes the app DB only."""
    env = make_env(tmp_path)
    event = env.client.post("/api/events", json={"name": "Gig"}).json()
    drop_file(event, "Dropped While Open.mp3")

    def blocked(_db_path):
        raise MutationBlockedError()

    monkeypatch.setattr(process_guard, "assert_mutation_ready", blocked)
    response = env.client.post(f"/api/events/{event['id']}/claim")

    assert response.status_code == 200
    assert response.json()["claimed"][0]["status"] == "ready"
    assert not env.deps.backups_root.exists()


def test_event_remove_of_an_adopted_track_ignores_it_for_good(tmp_path):
    env = make_env(tmp_path)
    event = env.client.post("/api/events", json={"name": "Gig"}).json()
    dropped = drop_file(event, "Dropped By Mistake.mp3")
    track = env.client.post(f"/api/events/{event['id']}/claim").json()["claimed"][0]

    removed = env.client.delete(f"/api/events/{event['id']}/tracks/{track['id']}")

    assert removed.status_code == 200
    row = env.conn.execute(
        "SELECT status, staging_file_path FROM event_tracks WHERE id = ?",
        (track["id"],),
    ).fetchone()
    # the row survives with its staged path: THAT is what makes the rejection
    # stick, since an unreferenced file is adopted again on the next claim
    assert (row["status"], row["staging_file_path"]) == ("ignored", str(dropped))
    assert env.client.post(f"/api/events/{event['id']}/claim").json() == {"claimed": []}
    tracks = env.client.get(f"/api/events/{event['id']}").json()["tracks"]
    assert len(tracks) == 1 and tracks[0]["status"] == "ignored"
    # its row still answers for the file: it is not one the list forgot
    assert env.client.get(f"/api/events/{event['id']}/unlisted").json() == {"unlisted": []}


def test_event_remove_of_a_downloaded_track_does_not_bring_it_back(tmp_path):
    """Same rule for a track the app downloaded: its file sits in the event's
    folder, so a deleted row came back as an adopted one on the next claim."""
    env = make_env(tmp_path)
    event = env.client.post("/api/events", json={"name": "Gig"}).json()
    track = env.client.post(
        f"/api/events/{event['id']}/tracks", json={"title": "Song", "artist": "A"}
    ).json()
    downloaded = drop_file(event, "A - Song.mp3")
    env.conn.execute(
        "UPDATE event_tracks SET status = 'ready', staging_file_path = ? WHERE id = ?",
        (str(downloaded), track["id"]),
    )

    env.client.delete(f"/api/events/{event['id']}/tracks/{track['id']}")

    assert env.client.post(f"/api/events/{event['id']}/claim").json() == {"claimed": []}
    tracks = env.client.get(f"/api/events/{event['id']}").json()["tracks"]
    assert [t["status"] for t in tracks] == ["ignored"]
    # its row still answers for the file: it is not one the list forgot
    assert env.client.get(f"/api/events/{event['id']}/unlisted").json() == {"unlisted": []}


def test_a_file_the_user_picks_makes_the_track_ready_to_apply(tmp_path):
    """The picked path used to be dropped and the row parked in 'relinked',
    a status no apply reads: the track never reached Rekordbox."""
    env = make_env(tmp_path)
    mine = tmp_path / "My own copy.wav"
    with wave.open(str(mine), "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(8000)
        audio.writeframes(b"\0\0" * 8000)
    event = env.client.post("/api/events", json={"name": "Gig"}).json()
    track = env.client.post(
        f"/api/events/{event['id']}/tracks", json={"title": "Song", "artist": "A"}
    ).json()
    _, rows = seed_source(
        env.conn,
        [{"spotify_track_id": "t1", "title": "Song", "artist": "A", "status": "missing"}],
    )
    for scope, row_id in (("event", track["id"]), ("library", rows[0]["id"])):
        url = f"/api/missing/{scope}/{row_id}/status"
        assert env.client.post(url, json={"status": "relinked"}).status_code == 400
        picked = env.client.post(url, json={"status": "relinked", "path": str(mine)})
        assert picked.status_code == 200, picked.text
        assert picked.json()["status"] == "ready"
        assert picked.json()["staging_file_path"] == str(mine)
    # a file of the user's own is never the event's to delete
    env.client.delete(f"/api/events/{event['id']}/tracks/{track['id']}")
    assert mine.exists()


def test_event_listing_does_not_count_an_ignored_row(tmp_path):
    env = make_env(tmp_path)
    event = env.client.post("/api/events", json={"name": "Gig"}).json()
    drop_file(event, "Kept.mp3")
    drop_file(event, "Dropped By Mistake.mp3")
    claimed = env.client.post(f"/api/events/{event['id']}/claim").json()["claimed"]
    rejected = next(t for t in claimed if "Mistake" in t["title"])
    env.client.delete(f"/api/events/{event['id']}/tracks/{rejected['id']}")

    listing = env.client.get("/api/events").json()["events"]

    # counted apart: the screen leaves the ignored ones out of its total
    assert listing[0]["counts"]["ignored"] == 1


def test_event_names_the_collection_entry_a_dropped_file_duplicates(
    tmp_path, monkeypatch
):
    """'Naming the duplicated entry' (5.7): the notice carries the TITLE and
    the ARTIST of the entry, so the user is told WHICH track they own."""
    env = make_env(
        tmp_path, rows=[rb_row("7", title="Via Con Me", artist="Paolo Conte")]
    )
    tag_file(monkeypatch, title="Via Con Me", artist="Paolo Conte")
    event = env.client.post("/api/events", json={"name": "Jo Helo"}).json()
    drop_file(event, "via-con-me.mp3")

    env.client.post(f"/api/events/{event['id']}/claim")
    track = env.client.get(f"/api/events/{event['id']}").json()["tracks"][0]

    assert track["duplicates_collection"] is True
    assert (track["duplicate_title"], track["duplicate_artist"]) == (
        "Via Con Me",
        "Paolo Conte",
    )


def test_event_read_reports_the_duplicate_without_a_readable_snapshot(
    tmp_path, monkeypatch
):
    """Cosmetic fields, best-effort like _try_match_event: an unreadable
    snapshot leaves both names null and the read still succeeds."""
    env = make_env(
        tmp_path, rows=[rb_row("7", title="Via Con Me", artist="Paolo Conte")]
    )
    tag_file(monkeypatch, title="Via Con Me", artist="Paolo Conte")
    event = env.client.post("/api/events", json={"name": "Jo Helo"}).json()
    drop_file(event, "via-con-me.mp3")
    env.client.post(f"/api/events/{event['id']}/claim")

    def stale(_storage_root):
        raise StaleSnapshotError("master.db kept changing")

    env.cache.get = stale
    response = env.client.get(f"/api/events/{event['id']}")

    assert response.status_code == 200
    track = response.json()["tracks"][0]
    assert track["duplicates_collection"] is True
    assert (track["duplicate_title"], track["duplicate_artist"]) == (None, None)


def test_event_restore_re_derives_a_rejected_track(tmp_path):
    """A rejection can be undone: the row goes back through match-then-claim
    and reaches 'ready' again on the file it still references."""
    env = make_env(tmp_path)
    event = env.client.post("/api/events", json={"name": "Gig"}).json()
    dropped = drop_file(event, "Dropped By Mistake.mp3")
    track = env.client.post(f"/api/events/{event['id']}/claim").json()["claimed"][0]
    env.client.delete(f"/api/events/{event['id']}/tracks/{track['id']}")

    restored = env.client.post(
        f"/api/events/{event['id']}/tracks/{track['id']}/restore"
    )

    assert restored.status_code == 200
    body = restored.json()
    assert (body["status"], body["staging_file_path"]) == ("ready", str(dropped))
    assert body["adopted"] is True
    tracks = env.client.get(f"/api/events/{event['id']}").json()["tracks"]
    assert [t["status"] for t in tracks] == ["ready"]


def test_event_restore_of_a_vanished_file_returns_missing(tmp_path):
    """Re-derived, NOT restored to the status it held when rejected: the
    file left in the meantime, so the track comes back 'missing'."""
    env = make_env(tmp_path)
    event = env.client.post("/api/events", json={"name": "Gig"}).json()
    dropped = drop_file(event, "Gone.mp3")
    track = env.client.post(f"/api/events/{event['id']}/claim").json()["claimed"][0]
    env.client.delete(f"/api/events/{event['id']}/tracks/{track['id']}")
    dropped.unlink()

    restored = env.client.post(
        f"/api/events/{event['id']}/tracks/{track['id']}/restore"
    )

    assert restored.status_code == 200
    assert restored.json()["status"] == "missing"


def test_event_restore_refuses_a_track_that_was_not_rejected(tmp_path):
    env = make_env(tmp_path)
    event = env.client.post("/api/events", json={"name": "Gig"}).json()
    drop_file(event, "Kept.mp3")
    track = env.client.post(f"/api/events/{event['id']}/claim").json()["claimed"][0]

    refused = env.client.post(
        f"/api/events/{event['id']}/tracks/{track['id']}/restore"
    )

    assert refused.status_code == 409
    tracks = env.client.get(f"/api/events/{event['id']}").json()["tracks"]
    assert tracks[0]["status"] == "ready"


def test_event_remove_still_deletes_a_spotify_track_and_refuses_applied(tmp_path):
    payloads = {
        "/tracks/x1": {"id": "x1", "name": "Linked", "artists": [{"name": "B"}]}
    }
    env = make_env(tmp_path, spotify_client=SimpleNamespace(get=lambda p: payloads[p]))
    event = env.client.post("/api/events", json={"name": "Gig"}).json()
    track = env.client.post(
        f"/api/events/{event['id']}/tracks", json={"spotify_track_id": "x1"}
    ).json()

    assert (
        env.client.delete(f"/api/events/{event['id']}/tracks/{track['id']}").status_code
        == 200
    )
    assert env.client.get(f"/api/events/{event['id']}").json()["tracks"] == []

    applied = env.client.post(
        f"/api/events/{event['id']}/tracks", json={"spotify_track_id": "x1"}
    ).json()
    env.conn.execute(
        "UPDATE event_tracks SET status = 'applied' WHERE id = ?", (applied["id"],)
    )
    refused = env.client.delete(f"/api/events/{event['id']}/tracks/{applied['id']}")
    assert refused.status_code == 409


def test_event_apply_and_reapply_wire_only_delta(tmp_path, monkeypatch):
    env = make_env(tmp_path)
    event = env.client.post("/api/events", json={"name": "Gig"}).json()
    calls = []

    def fake_apply(
        conn,
        db_path,
        backups_root,
        cache,
        storage_root,
        ev,
        *,
        only_delta=False,
        retention=20,
        **kwargs,
    ):
        calls.append(
            {"only_delta": only_delta, "retention": retention, "event_id": ev["id"]}
        )
        return {
            "noop": False,
            "applied": 2,
            "event_status": "applied",
            "tag_id": "1",
            "playlist_id": "2",
        }

    monkeypatch.setattr(api.events_service, "apply_event", fake_apply)
    body = {"review": reviewed(event)}
    assert env.client.post(f"/api/events/{event['id']}/apply", json=body).status_code == 200
    assert env.client.post(f"/api/events/{event['id']}/reapply", json=body).status_code == 200
    assert [c["only_delta"] for c in calls] == [False, True]
    assert calls[0]["event_id"] == event["id"]


def reviewed(event, *tracks):
    """What the confirmation sends back: the event and each track as shown."""
    return {**{key: event[key] for key in ("name", "default_tag", "created_at")}, "tracks": [
        {key: track[key] for key in ("id", "status", "content_id", "staging_file_path", "review_identity")}
        for track in tracks
    ]}


@pytest.mark.parametrize("operation", ["apply", "reapply"])
def test_event_apply_requires_the_exact_reviewed_delta(tmp_path, monkeypatch, operation):
    env = make_env(tmp_path, rows=[rb_row(7), rb_row(8)])
    event = env.client.post("/api/events", json={"name": "Gig"}).json()
    path = f"/api/events/{event['id']}"
    first = env.client.post(f"{path}/tracks", json={"title": "Mirage"}).json()
    second = env.client.post(f"{path}/tracks", json={"title": "Ondes"}).json()
    api.events_service.choose_match(env.conn, first, "7")
    review = {key: event[key] for key in ("name", "default_tag", "created_at")}
    review["tracks"] = [
        {
            "id": first["id"],
            "status": "matched",
            "content_id": "7",
            "staging_file_path": None,
            "review_identity": "first",
        },
    ]
    calls, sent = [], []

    def apply(*args, **kwargs):
        calls.append(kwargs["only_delta"])
        sent.append(kwargs["track_ids"])
        return {"noop": False, "applied": 2}

    def assert_stale(snapshot):
        response = env.client.post(f"{path}/{operation}", json={"review": snapshot})
        assert response.status_code == 409
        assert response.json()["error"] == "stale_snapshot"
        assert calls == []

    monkeypatch.setattr(api.events_service, "apply_event", apply)
    assert_stale(None)
    assert env.client.post(f"{path}/{operation}").status_code == 409  # no review, no write
    for key in ("name", "default_tag", "created_at"):
        assert_stale({**review, key: "changed"})
    assert_stale({**review, "tracks": [{**review["tracks"][0], "id": True}]})

    # A different version can replace the match without changing the count.
    api.events_service.choose_match(env.conn, first, "8")
    assert_stale(review)
    review["tracks"][0]["content_id"] = "8"

    # A download finishes while the confirmation is still on screen: it is not
    # sent, and sent only as it is.
    staged = drop_file(event, "Ondes.mp3")
    env.conn.execute(
        "UPDATE event_tracks SET status = 'ready', staging_file_path = ? WHERE id = ?",
        (str(staged), second["id"]),
    )
    assert env.client.post(f"{path}/{operation}", json={"review": review}).status_code == 200
    assert calls.pop() == (operation == "reapply") and sent.pop() == [first["id"]]
    review["tracks"].append(
        {
            "id": second["id"],
            "status": "ready",
            "content_id": None,
            "staging_file_path": "previous.mp3",
            "review_identity": "second",
        }
    )
    assert_stale(review)
    review["tracks"][1]["staging_file_path"] = str(staged)
    assert_stale({**review, "tracks": review["tracks"][::-1]})
    response = env.client.post(f"{path}/{operation}", json={"review": review})
    assert response.status_code == 200
    assert calls == [operation == "reapply"]


@pytest.mark.parametrize("gone", ["storage_root", "rekordbox_db_path"])
def test_an_unplugged_drive_stops_the_apply_and_loses_no_track(tmp_path, gone):
    env = make_env(tmp_path, rows=[rb_row(7)])
    event = env.client.post("/api/events", json={"name": "Gig"}).json()
    track = env.client.post(f"/api/events/{event['id']}/tracks", json={"title": "Mirage"}).json()
    api.events_service.choose_match(env.conn, track, "7")
    rows = env.client.get(f"/api/events/{event['id']}").json()["tracks"]
    unplugged = {"storage_root": env.storage, "rekordbox_db_path": env.db_file}[gone]
    unplugged.rename(tmp_path / "unplugged")
    response = env.client.post(f"/api/events/{event['id']}/apply", json={"review": reviewed(event, *rows)})
    assert response.status_code == 409
    assert response.json()["message"] == {
        "storage_root": "storage_unavailable", "rekordbox_db_path": "database_unavailable"}[gone]
    assert env.client.get(f"/api/events/{event['id']}").json()["tracks"] == rows


def test_event_delete_preview_default_and_consent_428(tmp_path, monkeypatch):
    env = make_env(tmp_path)
    event = env.client.post("/api/events", json={"name": "Gig"}).json()
    seen = []

    preview_plan = {"dry_run": True, "plan_version": 1, "event_id": event["id"]}

    def fake_delete(
        conn,
        db_path,
        backups_root,
        cache,
        storage_root,
        ev,
        *,
        dry_run=True,
        plan=None,
        consent_to_permanent_delete=False,
        retention=20,
        **kwargs,
    ):
        seen.append(
            {"dry_run": dry_run, "plan": plan, "consent": consent_to_permanent_delete}
        )
        if not dry_run and not consent_to_permanent_delete:
            raise PermanentDeleteConsentRequired(
                Path("/vol/x.mp3"), OSError("no trash")
            )
        return preview_plan if dry_run else {**preview_plan, "dry_run": False}

    monkeypatch.setattr(api.events_service, "delete_event", fake_delete)
    preview = env.client.post(f"/api/events/{event['id']}/delete")
    assert preview.status_code == 200
    assert preview.json()["dry_run"] is True  # preview is the DEFAULT (D11/D23)

    blocked = env.client.post(
        f"/api/events/{event['id']}/delete",
        json={"dry_run": False, "plan": preview_plan},
    )
    assert blocked.status_code == 428
    payload = blocked.json()
    assert payload["consent"] == "permanent_delete"
    assert payload["message_key"] == "safety.permanent_delete_consent"
    assert payload["path"] == "/vol/x.mp3"

    ok = env.client.post(
        f"/api/events/{event['id']}/delete",
        json={
            "dry_run": False,
            "plan": preview_plan,
            "consent_to_permanent_delete": True,
        },
    )
    assert ok.status_code == 200
    assert seen[-1] == {"dry_run": False, "plan": preview_plan, "consent": True}


def _staged_event_track(env, event, title, *, status, content_id=None, filename=None):
    """One event track row, with its staged file on disk when named."""
    path = None
    if filename is not None:
        path = Path(event["staging_dir"]) / "audio" / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"audio-" + filename.encode())
    cur = env.conn.execute(
        "INSERT INTO event_tracks (event_id, title, status, content_id,"
        " staging_file_path, origin) VALUES (?, ?, ?, ?, ?, 'manual')",
        (event["id"], title, status, content_id, str(path) if path else None),
    )
    return cur.lastrowid, path


def test_event_tracks_remove_guards_rekordbox_only_when_it_is_needed(tmp_path):
    """event-track-removal 4.1: a batch of never-applied rows has no
    Rekordbox footprint, so it must not demand a configured Rekordbox."""
    env = make_env(tmp_path)
    event = env.client.post("/api/events", json={"name": "Gig"}).json()
    ready, _ = _staged_event_track(env, event, "Ready", status="ready", filename="r.mp3")
    applied, _ = _staged_event_track(
        env, event, "Applied", status="applied", content_id="C1", filename="a.mp3"
    )
    env.deps.settings.update({"rekordbox_db_path": ""})  # not configured yet

    preview = env.client.post(
        f"/api/events/{event['id']}/tracks/remove", json={"track_ids": [ready]}
    )
    assert preview.status_code == 200
    assert preview.json()["needs_rekordbox"] is False

    blocked = env.client.post(
        f"/api/events/{event['id']}/tracks/remove", json={"track_ids": [applied]}
    )
    assert blocked.status_code == 400
    assert "rekordbox_db_path" in blocked.json()["message"]
    # An empty batch is a client bug, never an empty destructive run.
    assert env.client.post(
        f"/api/events/{event['id']}/tracks/remove", json={"track_ids": []}
    ).status_code == 400


def test_event_tracks_remove_round_trip_echoes_the_preview(tmp_path, monkeypatch):
    env = make_env(tmp_path)
    event = env.client.post("/api/events", json={"name": "Gig"}).json()
    going, staged = _staged_event_track(
        env, event, "Leaving", status="removed_upstream", filename="gone.mp3"
    )
    staying, kept = _staged_event_track(
        env, event, "Staying", status="ready", filename="stays.mp3"
    )
    trashed = []
    monkeypatch.setattr(
        api.event_remove, "delete_file", lambda p, **kw: trashed.append(str(p))
    )
    env.deps.settings.update({"rekordbox_db_path": ""})  # nothing to ask Rekordbox

    preview = env.client.post(
        f"/api/events/{event['id']}/tracks/remove", json={"track_ids": [going]}
    ).json()
    assert preview["dry_run"] is True
    assert preview["expected_file_deletions"] == [str(staged)]

    done = env.client.post(
        f"/api/events/{event['id']}/tracks/remove",
        json={
            "track_ids": [going],
            "dry_run": False,
            "plan": preview,
            "consent_to_permanent_delete": False,
        },
    )
    assert done.status_code == 200
    body = done.json()
    assert body["dry_run"] is False
    assert body["removed_tracks"] == [going] and body["removed_files"] == [str(staged)]
    assert trashed == [str(staged)]
    assert kept.is_file() and Path(event["staging_dir"]).is_dir()
    rows = {t["id"]: t for t in env.client.get(f"/api/events/{event['id']}").json()["tracks"]}
    assert rows[going]["status"] == "removed"
    assert rows[staying]["status"] == "ready"
    # A removed row is counted as such, never as one the event still carries.
    listed = next(
        e for e in env.client.get("/api/events").json()["events"] if e["id"] == event["id"]
    )
    assert listed["counts"] == {"ready": 1, "removed": 1}

    # The echoed plan is spent: replaying it is refused, nothing is redone.
    replay = env.client.post(
        f"/api/events/{event['id']}/tracks/remove",
        json={"track_ids": [going], "dry_run": False, "plan": preview},
    )
    assert replay.status_code == 400
    assert trashed == [str(staged)]


def test_event_tracks_remove_refuses_a_batch_with_an_unresolved_track(
    tmp_path, monkeypatch
):
    env = make_env(tmp_path)
    event = env.client.post("/api/events", json={"name": "Gig"}).json()
    track, _ = _staged_event_track(
        env, event, "Retained", status="applied", content_id="C1", filename="k.mp3"
    )
    plan = {
        "dry_run": True,
        "plan_version": 1,
        "event_id": event["id"],
        "needs_rekordbox": True,
        "fingerprint": [["1", "2"]],
        "tag_id": "T1",
        "tracks": [],
        "entries": [],
        "expected_file_deletions": [],
        "unresolved": [
            {
                "id": "retained_by_other_mytag-C1",
                "kind": "retained_by_other_mytag",
                "title": "Retained",
                "artist": None,
                "content_id": "C1",
                "retaining_mytags": ["Energy"],
                "resolution_options": ["remove_other_mytag", "delete_event"],
            }
        ],
        "validation": {},
    }
    monkeypatch.setattr(api.event_remove, "read_removal_plan", lambda *a: plan)

    preview = env.client.post(
        f"/api/events/{event['id']}/tracks/remove", json={"track_ids": [track]}
    )
    assert preview.status_code == 200
    assert preview.json()["unresolved"][0]["kind"] == "retained_by_other_mytag"

    blocked = env.client.post(
        f"/api/events/{event['id']}/tracks/remove",
        json={"track_ids": [track], "dry_run": False, "plan": plan},
    )
    assert blocked.status_code == 400
    assert "unresolved" in blocked.json()["message"]


# --- missing center ----------------------------------------------------------------


def test_missing_library_scope_lists_links_and_cycles_status(tmp_path):
    env = make_env(tmp_path)
    _source, _tracks = seed_source(
        env.conn,
        [
            {
                "spotify_track_id": "t1",
                "title": "Lost",
                "artist": "A",
                "isrc": "USXXX0000001",
                "status": "missing",
            }
        ],
    )
    listing = env.client.get("/api/missing/library").json()
    entry = listing["entries"][0]
    stores = {link["store"] for link in entry["purchase_links"]}
    assert stores == {"Beatport", "Bandcamp"}
    assert entry["relink_candidates"] == []

    row_id = entry["id"]
    bad = env.client.post(
        f"/api/missing/library/{row_id}/status", json={"status": "weird"}
    )
    assert bad.status_code == 400

    ignored = env.client.post(
        f"/api/missing/library/{row_id}/status", json={"status": "ignored"}
    ).json()
    assert ignored["prior_status"] == "missing"

    assert env.client.get("/api/missing/bogus").status_code == 400


def test_missing_collection_relink_requires_anlz_consent(tmp_path):
    env = make_env(tmp_path, rows=[rb_row("123", file_missing=True)])
    demo.silent_file(tmp_path / "found.wav")
    response = env.client.post(
        "/api/missing/collection/123/relink", json={"path": str(tmp_path / "found.wav")}
    )
    assert response.status_code == 428
    assert response.json()["consent"] == "anlz"
    # Consent given but the local file does not exist -> 404, nothing written.
    missing_file = env.client.post(
        "/api/missing/collection/123/relink",
        json={"path": str(tmp_path / "nope.mp3"), "anlz_consent": True},
    )
    assert missing_file.status_code == 404


def test_missing_relink_unknown_content_is_404_without_backup(tmp_path, monkeypatch):
    """A stale content_id (row deleted in Rekordbox since the snapshot) must
    map to a clean 404 - never a raw 500 - and waste no backup slot."""
    env = make_env(tmp_path, rows=[rb_row("GONE", file_missing=True)])
    target = tmp_path / "found.wav"
    demo.silent_file(target)

    class FakeRO:
        def execute(self, sql, params):
            return SimpleNamespace(fetchone=lambda: None)  # unknown content id

        def close(self):
            pass

    monkeypatch.setattr(api.missing_service, "open_readonly", lambda path: FakeRO())
    response = env.client.post(
        "/api/missing/collection/GONE/relink",
        json={"path": str(target), "anlz_consent": True},
    )
    assert response.status_code == 404
    assert response.json()["error"] == "not_found"
    assert not env.deps.backups_root.exists()  # no backup for a dead mutation


# --- duplicates --------------------------------------------------------------------


def _isrc_pair_rows():
    return [
        rb_row("1", isrc="USDUP0000001", title="Song", artist="A", bit_rate=320),
        rb_row("2", isrc="USDUP0000001", title="Song", artist="A", bit_rate=128),
    ]


def test_duplicates_keeper_and_dismiss(tmp_path):
    env = make_env(tmp_path, rows=_isrc_pair_rows())
    listed = env.client.get("/api/duplicates").json()
    (group,) = listed["groups"]
    assert group["method"] == "isrc"
    assert group["confidence"] == 99
    assert group["keeper"] == {"content_id": "1", "reason": "quality"}
    assert listed["fingerprint"] == [["db", 1]]

    env.client.post("/api/duplicates/dismiss", json={"group_key": group["key"]})
    assert env.client.get("/api/duplicates").json()["groups"] == []


def test_duplicates_exclude_streaming_rows(tmp_path):
    """An ISRC twin that is a streaming reference never joins a duplicate
    group - there is no file to deduplicate."""
    rows = _isrc_pair_rows() + [
        rb_row(
            "S",
            isrc="USDUP0000001",
            title=None,
            artist=None,
            file_path="spotify:track:190jyVPH",
            spotify_track_id="190jyVPH",
        )
    ]
    env = make_env(tmp_path, rows=rows)
    (group,) = env.client.get("/api/duplicates").json()["groups"]
    assert sorted(m["content_id"] for m in group["members"]) == ["1", "2"]


@pytest.fixture
def duplicate_review(tmp_path, monkeypatch):
    """Two copies on disk and a real app database, without a Rekordbox install."""
    rows = _isrc_pair_rows()
    paths = [tmp_path / "first.mp3", tmp_path / "second.mp3"]
    for row, path in zip(rows, paths):
        path.write_bytes(b"recording")
        row["file_path"] = str(path)
    env = make_env(tmp_path, rows)
    calls = []

    @contextmanager
    def fake_mutate(*args, expected_fingerprint, **kwargs):
        calls.append(("start", expected_fingerprint))
        try:
            yield "db"
            kwargs["link_write"].stage()
        except BaseException:
            calls.append("rollback")
            raise
        calls.append("commit")

    def unexpected_delete(*args, **kwargs):
        pytest.fail("duplicate resolution must leave every audio file in place")

    monkeypatch.setattr(api, "delete_file", unexpected_delete, raising=False)
    monkeypatch.setattr(api, "mutate", fake_mutate)
    monkeypatch.setattr(
        api, "reassign_memberships", lambda db, a, b: calls.append(("move", a, b))
    )
    monkeypatch.setattr(
        api, "soft_delete_content", lambda db, cid: calls.append(("remove", cid))
    )
    listed = env.client.get("/api/duplicates").json()
    env.selection = {
        "keeper_content_id": "1",
        "loser_content_ids": ["2"],
        "fingerprint": listed["fingerprint"],
    }
    env.calls = calls
    env.paths = paths
    try:
        yield env
    finally:
        env.client.close()
        env.conn.close()


def test_duplicates_resolve_moves_all_links_and_preserves_every_file(duplicate_review):
    env = duplicate_review
    _, (followed,) = seed_source(
        env.conn, [{"spotify_track_id": "t1", "status": "matched", "content_id": "2"}]
    )
    event = env.client.post("/api/events", json={"name": "Gig", "manual": True}).json()
    env.conn.execute(
        "INSERT INTO event_tracks (event_id, title, status, content_id, chosen_content_id) "
        "VALUES (?, 'Song', 'applied', '2', '2')",
        (event["id"],),
    )

    response = env.client.post("/api/duplicates/resolve", json=env.selection)
    assert response.status_code == 200
    assert response.json() == {
        "keeper": "1",
        "soft_deleted": ["2"],
        "files": [{"content_id": "2", "path": str(env.paths[1].resolve()), "result": "kept"}],
    }
    assert env.calls == [
        ("start", (("db", 1),)), ("move", "2", "1"), ("remove", "2"), "commit",
    ]
    assert all(path.read_bytes() == b"recording" for path in env.paths)
    assert repos.get_track(env.conn, followed["id"])["content_id"] == "1"
    (played,) = env.conn.execute(
        "SELECT content_id, chosen_content_id FROM event_tracks"
    ).fetchall()
    assert tuple(played) == ("1", "1")


def test_a_tag_gone_from_rekordbox_is_named_in_the_refusal():
    response = api._error_response(api.MissingTagsError({"Rock", "House"}))
    assert response.status_code == 409
    body = json.loads(response.body)
    assert (body["error"], body["tags"]) == ("missing_tags", "House, Rock")


@pytest.mark.parametrize("legacy_path", [False, True])
def test_duplicates_resolve_shared_keeper_file(duplicate_review, legacy_path):
    env = duplicate_review
    shared = env.storage / "inbox" / "song.mp3"
    shared.parent.mkdir()
    shared.write_bytes(b"shared")
    env.cache.rows[0]["file_path"] = str(shared)
    env.cache.rows[1]["file_path"] = (
        f"/{env.storage.name}/inbox/song.mp3" if legacy_path else str(shared)
    )
    response = env.client.post("/api/duplicates/resolve", json=env.selection)
    assert response.status_code == 200
    assert response.json()["files"][0]["result"] == "kept_keeper_file"
    assert shared.read_bytes() == b"shared"


@pytest.mark.parametrize(
    "change,status",
    [
        ({"keeper_content_id": "2"}, 400),
        ({"loser_content_ids": ["2", "2"]}, 400),
        ({"fingerprint": None}, 400),
        ({"fingerprint": []}, 400),
        ({"fingerprint": [["db", 2]]}, 409),
        ({"keeper_content_id": "9"}, 409),
        ({"loser_content_ids": ["2", "3"]}, 409),
    ],
)
def test_duplicates_require_distinct_ids_and_an_exact_scan(duplicate_review, change, status):
    env = duplicate_review
    result = env.client.post("/api/duplicates/resolve", json={**env.selection, **change})
    assert result.status_code == status
    assert env.calls == []


def test_duplicates_reject_incomplete_or_dismissed_groups(duplicate_review):
    env = duplicate_review
    third = {**env.cache.rows[1], "content_id": "3"}
    env.cache.rows.append(third)
    assert env.client.post("/api/duplicates/resolve", json=env.selection).status_code == 409
    env.cache.rows.pop()
    env.client.post("/api/duplicates/dismiss", json={"group_key": "1|2"})
    assert env.client.post("/api/duplicates/resolve", json=env.selection).status_code == 409
    assert env.calls == []


@pytest.mark.parametrize("ownership", ["permanent_library", "app_managed", "external"])
def test_duplicates_ignore_legacy_deletion_consent(duplicate_review, ownership):
    env = duplicate_review
    env.cache.rows[1]["ownership"] = ownership
    payload = {**env.selection, "consent_to_permanent_delete": True}
    result = env.client.post("/api/duplicates/resolve", json=payload)
    assert result.status_code == 200
    assert result.json()["files"][0]["result"] == "kept"
    assert env.paths[1].read_bytes() == b"recording"


def test_duplicates_never_trash_another_active_reference(duplicate_review):
    env = duplicate_review
    env.cache.rows.append(rb_row("3", title="Other", file_path=str(env.paths[1])))
    result = env.client.post("/api/duplicates/resolve", json=env.selection)
    assert result.status_code == 200
    assert result.json()["soft_deleted"] == ["2"]
    assert env.paths[1].read_bytes() == b"recording"


@pytest.mark.parametrize("condition", ["unmounted", "empty", "directory"])
def test_duplicates_refuse_an_unavailable_keeper(duplicate_review, condition):
    env = duplicate_review
    keeper, other = env.paths
    keeper.rename(keeper.with_suffix(".offline"))
    if condition == "empty":
        keeper.touch()
    elif condition == "directory":
        keeper.mkdir()
    result = env.client.post("/api/duplicates/resolve", json=env.selection)
    assert result.status_code == 409
    assert env.calls == []
    assert other.read_bytes() == b"recording"


def test_duplicates_require_the_copy_with_cues_to_be_kept(duplicate_review):
    env = duplicate_review
    env.cache.rows[1]["cue_count"] = 9
    group, = env.client.get("/api/duplicates").json()["groups"]
    assert group["keeper"] == {"content_id": "2", "reason": "cues"}
    assert group["blocked_reason"] is None
    assert env.client.post("/api/duplicates/resolve", json=env.selection).status_code == 409
    assert env.calls == []
    env.selection.update(keeper_content_id="2", loser_content_ids=["1"])
    assert env.client.post("/api/duplicates/resolve", json=env.selection).status_code == 200


@pytest.mark.parametrize(
    "reason",
    ["incompatible_metadata", "multiple_cued_tracks", "no_available_file", "cued_file_unavailable"],
)
def test_duplicates_blocked_in_preview_and_on_write(duplicate_review, reason):
    env = duplicate_review
    if reason == "incompatible_metadata":
        env.cache.rows[0]["duration_ms"] = 0
    elif reason == "multiple_cued_tracks":
        for row in env.cache.rows:
            row["cue_count"] = 1
    elif reason == "cued_file_unavailable":
        env.cache.rows[1]["cue_count"] = 1
        env.paths[1].rename(env.paths[1].with_suffix(".offline"))
    else:
        for path in env.paths:
            path.rename(path.with_suffix(".offline"))
    group, = env.client.get("/api/duplicates").json()["groups"]
    assert group["blocked_reason"] == reason
    assert env.client.post("/api/duplicates/resolve", json=env.selection).status_code == 409
    assert env.calls == []


def test_duplicates_refuse_a_different_file_at_the_path_just_opened(duplicate_review, monkeypatch):
    from pathlib import Path

    env = duplicate_review
    keeper, other = env.paths
    original = Path.open

    def replace_once(path, *args, **kwargs):
        opened = original(path, *args, **kwargs)
        if path == keeper:
            monkeypatch.setattr(Path, "open", original)
            keeper.rename(keeper.with_suffix(".offline"))
            keeper.write_bytes(b"a different recording")
        return opened

    monkeypatch.setattr(Path, "open", replace_once)
    assert env.client.post("/api/duplicates/resolve", json=env.selection).status_code == 409
    assert env.calls == []
    assert other.read_bytes() == b"recording"


@pytest.mark.parametrize("replaced", [False, True])
def test_duplicates_roll_back_links_if_keeper_changes_during_write(
    duplicate_review, monkeypatch, replaced
):
    env = duplicate_review
    _, (track,) = seed_source(
        env.conn, [{"spotify_track_id": "x", "status": "matched", "content_id": "2"}]
    )
    keeper, other = env.paths
    def replace_keeper(*args):
        keeper.rename(keeper.with_suffix(".offline"))
        if replaced:
            keeper.write_bytes(b"a different recording")

    monkeypatch.setattr(api, "soft_delete_content", replace_keeper)
    assert env.client.post("/api/duplicates/resolve", json=env.selection).status_code == 409
    assert env.calls[-1] == "rollback"
    assert repos.get_track(env.conn, track["id"])["content_id"] == "2"
    assert not env.conn.in_transaction
    assert other.read_bytes() == b"recording"


def test_duplicates_roll_back_every_link_if_the_last_update_fails(duplicate_review):
    import sqlite3

    env = duplicate_review
    _, (track,) = seed_source(
        env.conn, [{"spotify_track_id": "x", "status": "matched", "content_id": "2"}]
    )
    event = env.client.post("/api/events", json={"name": "Gig", "manual": True}).json()
    env.conn.execute(
        "INSERT INTO event_tracks (event_id, title, status, content_id, chosen_content_id) "
        "VALUES (?, 'Song', 'applied', '2', '2')",
        (event["id"],),
    )
    env.conn.execute(
        "CREATE TRIGGER stop_update BEFORE UPDATE OF chosen_content_id ON event_tracks "
        "BEGIN SELECT RAISE(ABORT, 'update failed'); END"
    )
    with pytest.raises(sqlite3.IntegrityError, match="update failed"):
        api.duplicates_resolve(env.deps, None, env.selection)
    assert env.calls[-1] == "rollback"
    assert repos.get_track(env.conn, track["id"])["content_id"] == "2"
    row = env.conn.execute("SELECT content_id, chosen_content_id FROM event_tracks").fetchone()
    assert tuple(row) == ("2", "2")
    assert not env.conn.in_transaction


# --- untagged ----------------------------------------------------------------------


def test_untagged_list_categorizes(tmp_path):
    rows = [
        rb_row("1", title="", artist="X"),  # junk: empty title
        rb_row("2", title="Fresh One", artist="Y"),
        rb_row("3", title="Tagged", artist="Z", tags=["Techno", "Rock"]),
    ]
    env = make_env(tmp_path, rows=rows)
    tracks = env.client.get("/api/untagged").json()["tracks"]
    assert [t["category"] for t in tracks] == ["junk", "review"]


def test_untagged_tag_gives_each_track_its_tags_in_one_mutate(tmp_path, monkeypatch):
    env = make_env(tmp_path, rows=[rb_row("1"), rb_row("2")])
    mutations, tagged = [], []

    @contextmanager
    def fake_mutate(*args, **kwargs):
        mutations.append(kwargs["backup_reason"])
        yield "db"

    monkeypatch.setattr(api, "mutate", fake_mutate)
    monkeypatch.setattr(
        api.library_service, "library_tag_ids", lambda path, names: {n: f"id-{n}" for n in names}
    )
    monkeypatch.setattr(
        api, "apply_tag_delta", lambda db, cid, add_tag_ids: tagged.append((cid, add_tag_ids))
    )

    def tag(tags):
        return env.client.post(
            "/api/untagged/tag",
            json={"tags": tags, "fingerprint": env.cache.current_fingerprint},
        )

    assert tag({"1": ["Rock"], "2": ["Rock", "Pop"]}).json() == {"tagged": ["1", "2"]}
    assert mutations == ["untagged_tag"]
    assert tagged == [("1", ["id-Rock"]), ("2", ["id-Rock", "id-Pop"])]

    assert tag({"9": ["Rock"]}).status_code == 404
    assert tag({"1": []}).status_code == 400
    assert tag(["1"]).status_code == 400
    assert mutations == ["untagged_tag"]  # refused before any backup


def test_untagged_delete_is_ownership_neutral_and_reports_stale_rows(
    tmp_path, monkeypatch
):
    rows = [
        rb_row("1"),
        rb_row("2", ownership="permanent_library"),
        rb_row("3", tags=["Techno"]),
    ]
    env = make_env(tmp_path, rows=rows)
    deleted = []

    @contextmanager
    def fake_mutate(
        db_path,
        backups_root,
        *,
        retention,
        expected_fingerprint=None,
        open_db,
        invalidate_cache=None,
        **kwargs,
    ):
        yield "db"

    monkeypatch.setattr(api, "mutate", fake_mutate)
    monkeypatch.setattr(api, "soft_delete_content", lambda db, cid: deleted.append(cid))
    response = env.client.post(
        "/api/untagged/delete", json={"content_ids": ["1", "2", "3", "9"]}
    )
    assert response.status_code == 200
    body = response.json()
    assert body["soft_deleted"] == ["1", "2"] == deleted
    assert {(s["content_id"], s["reason"]) for s in body["skipped"]} == {
        ("3", "tagged"),
        ("9", "not_found"),
    }


def test_mutation_blocked_maps_to_423(tmp_path, monkeypatch):
    env = make_env(tmp_path, rows=[rb_row("1")])

    def blocked(db_path):
        raise MutationBlockedError()

    monkeypatch.setattr(process_guard, "assert_mutation_ready", blocked)
    response = env.client.post("/api/untagged/delete", json={"content_ids": ["1"]})
    assert response.status_code == 423
    body = response.json()
    assert body["message_key"] == "safety.mutation_blocked"
    assert "quit Rekordbox" in body["message"]
    # Guard fires at step (a): no backup dir was ever created.
    assert not env.deps.backups_root.exists()


# --- smart fixes -------------------------------------------------------------------


def test_smartfixes_dry_run_works_while_rekordbox_is_running(tmp_path, monkeypatch):
    env = make_env(tmp_path, rows=[rb_row("1", title="Song   Twice")])

    def blocked(_db_path):
        raise MutationBlockedError()

    monkeypatch.setattr(process_guard, "assert_mutation_ready", blocked)
    response = env.client.get("/api/smartfixes")

    assert response.status_code == 200
    assert response.json()["payload"][0]["after"] == "Song Twice"
    assert not env.deps.backups_root.exists()


def test_smartfixes_execute_is_guarded_before_backup(tmp_path, monkeypatch):
    env = make_env(tmp_path, rows=[rb_row("1", title="Song   Twice")])
    dry = env.client.get("/api/smartfixes").json()

    def blocked(_db_path):
        raise MutationBlockedError()

    monkeypatch.setattr(process_guard, "assert_mutation_ready", blocked)
    response = env.client.post("/api/smartfixes/execute", json=dry)

    assert response.status_code == 423
    assert response.json()["error"] == "mutation_blocked"
    assert not env.deps.backups_root.exists()


def test_smartfixes_dry_run_and_execute_wiring(tmp_path, monkeypatch):
    rows = [rb_row("1", title="Song   Twice", artist="A")]
    env = make_env(tmp_path, rows=rows)
    dry = env.client.get("/api/smartfixes").json()
    assert dry["payload"] == [
        {
            "content_id": "1",
            "field": "title",
            "before": "Song   Twice",
            "after": "Song Twice",
        }
    ]
    assert dry["fingerprint"] == [["db", 1]]

    captured = {}

    def fake_execute(
        db_path,
        backups_root,
        cache,
        storage_root,
        dry_payload,
        *,
        retention=20,
        **kwargs,
    ):
        captured.update(dry_payload)
        captured["storage_root"] = storage_root
        return {"fields_applied": 1, "tracks_touched": 1}

    monkeypatch.setattr(api.smartfixes_run, "execute", fake_execute)
    response = env.client.post("/api/smartfixes/execute", json=dry)
    assert response.status_code == 200
    # JSON round-trip must restore the EXACT tuple fingerprint mutate compares.
    assert captured["fingerprint"] == (("db", 1),)
    assert captured["storage_root"] == str(env.storage)


def test_smartfixes_include_permanent_library_tracks(tmp_path, monkeypatch):
    """Smart Fixes metadata writes are independent of file ownership."""
    rows = [rb_row("p1", title="Bad   Title", ownership="permanent_library")]
    env = make_env(tmp_path, rows=rows)

    dry = env.client.get("/api/smartfixes").json()
    assert [c["content_id"] for c in dry["payload"]] == ["p1"]

    applied = []

    @contextmanager
    def fake_mutate(
        db_path,
        backups_root,
        *,
        retention,
        expected_fingerprint=None,
        open_db,
        invalidate_cache=None,
        **kwargs,
    ):
        yield "db"

    monkeypatch.setattr(api.smartfixes_run, "mutate", fake_mutate)
    monkeypatch.setattr(
        api.smartfixes_run,
        "set_content_fields",
        lambda db, cid, changes: applied.append((cid, changes)),
    )
    ok = env.client.post("/api/smartfixes/execute", json=dry)
    assert ok.status_code == 200
    assert applied == [("p1", {"title": "Bad Title"})]


def test_smartfixes_execute_accepts_whole_tracks_of_the_plan_and_nothing_else(
    tmp_path, monkeypatch
):
    env = make_env(
        tmp_path,
        rows=[
            rb_row("1", title="Song (feat. Guest)", artist="Main"),
            rb_row("2", artist="Artist  Two"),
        ],
    )
    dry = env.client.get("/api/smartfixes").json()
    assert [c["content_id"] for c in dry["payload"]] == ["1", "1", "2"]
    assert dry["tracks"]["1"] == {"title": "Song (feat. Guest)", "artist": "Main"}

    changed = [dict(change) for change in dry["payload"]]
    changed[0]["after"] = "Hacked"
    enriched = [dict(change) for change in dry["payload"]]
    enriched[0]["rule"] = "unexpected"
    wrong_type = [dict(change) for change in dry["payload"]]
    wrong_type[0]["content_id"] = 1
    forged_payloads = (
        dry["payload"][1:],  # half of track 1: its guest would be lost
        list(reversed(dry["payload"])),
        dry["payload"] + [dry["payload"][0]],
        changed,
        enriched,
        wrong_type,
        ["not a change"],
    )

    for payload in forged_payloads:
        refused = env.client.post(
            "/api/smartfixes/execute",
            json={"payload": payload, "fingerprint": dry["fingerprint"]},
        )
        assert refused.status_code == 400
        assert "exactly match" in refused.json()["message"]
    assert not env.deps.backups_root.exists()

    written = {}

    @contextmanager
    def fake_mutate(*args, **kwargs):
        yield "db"

    monkeypatch.setattr(api.smartfixes_run, "mutate", fake_mutate)
    monkeypatch.setattr(
        api.smartfixes_run,
        "set_content_fields",
        lambda db, content_id, changes: written.update({content_id: changes}),
    )
    accepted = env.client.post(
        "/api/smartfixes/execute",
        json={"payload": dry["payload"][:2], "fingerprint": dry["fingerprint"]},
    )
    assert accepted.json() == {"fields_applied": 2, "tracks_touched": 1}
    assert written == {"1": {"title": "Song", "artist": "Main feat. Guest"}}


def test_smartfixes_execute_requires_the_preview_fingerprint(tmp_path):
    env = make_env(tmp_path, rows=[rb_row("1", title="Song   Twice")])
    dry = env.client.get("/api/smartfixes").json()
    response = env.client.post(
        "/api/smartfixes/execute", json={"payload": dry["payload"]}
    )
    assert response.status_code == 400
    assert not env.deps.backups_root.exists()


def test_smartfixes_execute_stale_snapshot_is_409(tmp_path, monkeypatch):
    env = make_env(tmp_path, rows=[rb_row("1", title="Song   Twice")])
    monkeypatch.setattr(process_guard, "assert_mutation_ready", lambda db_path: None)
    dry = env.client.get("/api/smartfixes").json()
    dry["fingerprint"] = [["stale", 0]]  # the DB "changed" since the preview
    response = env.client.post("/api/smartfixes/execute", json=dry)
    assert response.status_code == 409
    body = response.json()
    assert body["error"] == "stale_snapshot"
    assert body["action"] == "rerun_dry_run"
    assert not env.deps.backups_root.exists()  # abort BEFORE any backup/write


# --- settings ----------------------------------------------------------------------


def test_settings_get_update_and_f15_path_validation(tmp_path):
    env = make_env(tmp_path)
    current = env.client.get("/api/settings").json()
    assert current["storage_root"] == str(env.storage)

    bad_root = env.client.put(
        "/api/settings", json={"storage_root": str(tmp_path / "missing-dir")}
    )
    assert bad_root.status_code == 400

    bad_db = env.client.put(
        "/api/settings", json={"rekordbox_db_path": str(env.storage / "nope.db")}
    )
    assert bad_db.status_code == 400

    unknown = env.client.put("/api/settings", json={"nope": 1})
    assert unknown.status_code == 400

    updated = env.client.put("/api/settings", json={"language": "fr"}).json()
    assert updated["language"] == "fr"


# --- doctor ------------------------------------------------------------------------


def test_doctor_backups_restore_and_retention(tmp_path, monkeypatch):
    env = make_env(tmp_path)
    monkeypatch.setattr(process_guard, "assert_mutation_ready", lambda db_path: None)
    backups_root = env.deps.backups_root
    env.db_file.write_bytes(b"OLD CONTENT")
    monkeypatch.setattr(backup, "_timestamp", lambda: "20260101-000000")
    fake = backup.create_backup(
        env.db_file,
        backups_root,
        retention=0,
        app_db_path=env.deps.app_db_path,
    )
    (backups_root / "not-a-backup").mkdir()  # never listed, never restorable

    listing = env.client.get("/api/doctor/backups").json()["backups"]
    assert [b["name"] for b in listing] == ["rekordbox-db-20260101-000000"]
    assert listing[0]["coherent"] is True
    assert "master.db" in listing[0]["files"]

    env.db_file.write_bytes(b"LIVE CONTENT")
    restored = env.client.post(f"/api/doctor/backups/{fake.name}/restore")
    assert restored.status_code == 200
    assert env.db_file.read_bytes() == b"OLD CONTENT"
    assert restored.json()["pre_restore_snapshot"]  # restore is itself reversible
    assert env.cache.invalidated >= 1

    assert env.client.post("/api/doctor/backups/..%2Fx/restore").status_code in (
        400,
        404,
    )
    missing = env.client.post(
        "/api/doctor/backups/rekordbox-db-19990101-000000/restore"
    )
    assert missing.status_code == 404


def test_doctor_logs_tail(tmp_path):
    env = make_env(tmp_path)
    assert env.client.get("/api/doctor/logs").json() == {
        "configured": False,
        "lines": [],
    }
    Path(env.deps.log_path).write_text("one\ntwo\nthree\nfour\n")
    body = env.client.get("/api/doctor/logs", params={"lines": 2}).json()
    assert body["configured"] is True
    assert body["lines"] == ["three", "four"]


# --- spotify authorize -------------------------------------------------------------


def test_spotify_authorize(tmp_path, monkeypatch):
    filled = []
    monkeypatch.setattr(api, "start_filling_covers", filled.append)
    env = make_env(tmp_path)
    assert env.client.get("/api/spotify/authorize").status_code == 503
    listener = FakeOAuthListener()
    auth = SimpleNamespace(
        begin_authorization=lambda: "https://accounts.spotify.com/authorize?x=1",
        handle_callback=lambda params: {"ok": True},
    )
    env2 = make_env(
        tmp_path / "b",
        spotify_auth=auth,
        oauth_listener=listener,
    )
    body = env2.client.get("/api/spotify/authorize").json()
    assert body["url"].startswith("https://accounts.spotify.com/authorize")
    assert listener.starts[0][0]({"code": "c"}) == {"ok": True}
    assert filled == [env2.deps]
    assert listener.starts[0][1] is None


def test_spotify_authorize_reports_exact_callback_port_collision(tmp_path):
    listener = FakeOAuthListener(OAuthCallbackPortInUseError("127.0.0.1", 8765))
    env = make_env(
        tmp_path,
        spotify_auth=SimpleNamespace(
            begin_authorization=lambda: "must not be called",
            handle_callback=lambda params: {"ok": True},
        ),
        oauth_listener=listener,
    )
    response = env.client.get("/api/spotify/authorize")
    assert response.status_code == 409
    assert response.json()["error"] == "oauth_callback_port_in_use"
    assert "127.0.0.1:8765" in response.json()["message"]


def test_spotify_disconnect_deletes_relationships_without_touching_rekordbox(tmp_path):
    secrets = SecretsStore(tmp_path / "secrets")
    secrets.set(ACCESS_TOKEN, "access")
    secrets.set(REFRESH_TOKEN, "refresh")
    auth = SpotifyAuth(lambda: "a" * 32, secrets)
    auth.begin_authorization()
    listener = FakeOAuthListener()
    env = make_env(tmp_path, spotify_auth=auth, oauth_listener=listener)
    env.deps.settings.update({"spotify_client_id": "a" * 32})

    source, tracks = seed_source(
        env.conn,
        [
            {
                "spotify_track_id": "track-1",
                "title": "Track one",
                "artist": "Artist",
                "status": "missing",
            }
        ],
    )
    env.conn.execute(
        "INSERT INTO sync_runs (source_id, started_at) VALUES (?, '2026-07-14')",
        (source["id"],),
    )
    event = api.events_service.create_event(
        env.conn,
        env.storage,
        "Local event",
        spotify_playlist_id="B" * 22,
    )
    event_track = api.events_service.add_track(
        env.conn,
        event,
        spotify_track_id="spotify-event-track",
        resolver=lambda _track_id: {"title": "Keep locally", "artist": "Artist"},
    )
    env.conn.execute(
        "INSERT INTO acquisition_jobs (scope, ref, title, status) "
        "VALUES ('library', ?, 'Track one', 'downloaded')",
        (str(tracks[0]["id"]),),
    )
    env.conn.execute(
        "INSERT INTO acquisition_jobs (scope, ref, title, status) "
        "VALUES ('event', ?, 'Keep locally', 'downloaded')",
        (str(event_track["id"]),),
    )
    env.conn.execute(
        "INSERT INTO acquisition_jobs (scope, ref, title, status) "
        "VALUES ('collection', '42', 'Collection track', 'downloaded')"
    )
    env.conn.execute(
        "INSERT INTO plays (uuid, rb_history_id, spotify_track_id, played_at, cover_url)"
        " VALUES ('u', 'h', 'streamed', '2026-01-01 20:00:00', 'https://i.scdn.co/image/s')"
    )
    rekordbox_before = env.db_file.read_bytes()

    response = env.client.delete("/api/spotify/session")
    assert response.status_code == 200
    assert env.conn.execute("SELECT cover_url FROM plays").fetchone()[0] is None
    assert response.json() == {
        "disconnected": True,
        "rekordbox_changed": False,
        "sources": 1,
        "library_tracks": 1,
        "sync_runs": 1,
        "events_detached": 1,
        "event_tracks_detached": 1,
        "acquisition_jobs_deleted": 2,
    }
    assert secrets.get(ACCESS_TOKEN) is None
    assert secrets.get(REFRESH_TOKEN) is None
    assert auth._state is None
    assert auth._verifier is None
    assert listener.stops == 1
    assert env.deps.settings.get("spotify_client_id") == "a" * 32
    assert env.conn.execute("SELECT COUNT(*) FROM sources").fetchone()[0] == 0
    detached_event = env.conn.execute(
        "SELECT spotify_playlist_id FROM events WHERE id = ?", (event["id"],)
    ).fetchone()[0]
    assert detached_event == f"manual:{event['slug']}"
    detached_track = env.conn.execute(
        "SELECT spotify_track_id, title FROM event_tracks WHERE id = ?",
        (event_track["id"],),
    ).fetchone()
    assert tuple(detached_track) == (None, "Keep locally")
    jobs = env.conn.execute(
        "SELECT scope, ref FROM acquisition_jobs ORDER BY id"
    ).fetchall()
    assert [tuple(row) for row in jobs] == [("collection", "42")]
    assert env.db_file.read_bytes() == rekordbox_before

    again = env.client.delete("/api/spotify/session").json()
    assert again["disconnected"] is True
    assert all(
        again[key] == 0
        for key in (
            "sources",
            "library_tracks",
            "sync_runs",
            "events_detached",
            "event_tracks_detached",
            "acquisition_jobs_deleted",
        )
    )
    assert listener.stops == 2
    secrets.close()


# --- M4.2 sidecar surface completion (G1-G5) -----------------------------------------


def test_status_reports_rb_and_spotify_truthfully(tmp_path, monkeypatch):
    """G1: read-only status from the real guard probe + token presence."""
    env = make_env(
        tmp_path,
        spotify_auth=SimpleNamespace(
            connected=lambda: True,
            authorization_status=lambda: {"pending": True, "result": None},
            handle_callback=lambda params: {"ok": True},
        ),
    )
    monkeypatch.setattr(process_guard, "is_rekordbox_running", lambda: True)
    assert env.client.get("/api/status").json() == {
        "rb_open": True,
        "unavailable_paths": [],
        "spotify_connected": True,
        "spotify_authorization_pending": True,
        "spotify_authorization_result": None,
    }
    monkeypatch.setattr(process_guard, "is_rekordbox_running", lambda: False)
    bare = make_env(tmp_path / "bare")  # no spotify_auth wired
    assert bare.client.get("/api/status").json() == {
        "rb_open": False,
        "unavailable_paths": [],
        "spotify_connected": False,
        "spotify_authorization_pending": False,
        "spotify_authorization_result": None,
    }


def test_track_candidates_scored_shape(tmp_path):
    """G2 read half: matcher-scored shortlist, ISRC pinned first, capped."""
    rows = [
        rb_row(
            "exact", title="Whatever", artist="Whoever", isrc="USX17600001",
            resolved_path="/Volumes/Club/exact.mp3", analysed=1,
        ),
        rb_row("close", title="Song", artist="A", analysed=None),
        rb_row("far", title="Completely Different", artist="Zzz"),
    ]
    env = make_env(tmp_path, rows=rows)
    _, tracks = seed_source(
        env.conn,
        [
            {
                "spotify_track_id": "t1",
                "title": "Song",
                "artist": "A",
                "isrc": "USX17600001",
                "status": "conflict",
            }
        ],
    )
    body = env.client.get(f"/api/library/tracks/{tracks[0]['id']}/candidates").json()
    assert body["track_id"] == tracks[0]["id"]
    candidates = body["candidates"]
    assert [c["content_id"] for c in candidates[:2]] == ["exact", "close"]
    assert candidates[0]["confidence"] == 100
    assert candidates[0]["file_path"] == "/Volumes/Club/exact.mp3"
    assert candidates[0]["format"] == "MP3"
    assert candidates[0]["analysed"] is True
    assert candidates[1]["file_path"] == "/music/close.mp3"
    assert candidates[1]["analysed"] is None
    assert set(candidates[0]) == {
        "content_id",
        "title",
        "artist",
        "duration_ms",
        "bit_rate",
        "confidence",
        "file_path",
        "format",
        "analysed",
    }
    confidences = [c["confidence"] for c in candidates]
    assert confidences == sorted(confidences, reverse=True)


def test_track_manual_match_transition(tmp_path):
    """G2 write half: manual confirm -> matched/manual/100; refusal rules
    mirror the automatic re-match."""
    env = make_env(tmp_path, rows=[rb_row("42")])
    _, tracks = seed_source(
        env.conn,
        [
            {
                "spotify_track_id": "t1",
                "title": "X",
                "artist": "A",
                "status": "conflict",
            },
            {
                "spotify_track_id": "t2",
                "title": "Y",
                "artist": "B",
                "status": "ignored",
            },
        ],
    )
    updated = env.client.post(
        f"/api/library/tracks/{tracks[0]['id']}/match", json={"content_id": "42"}
    ).json()
    assert updated["status"] == "matched"
    assert updated["content_id"] == "42"
    assert updated["match_method"] == "manual"
    assert updated["confidence"] == 100

    unknown = env.client.post(
        f"/api/library/tracks/{tracks[0]['id']}/match", json={"content_id": "999"}
    )
    assert unknown.status_code == 404

    refused = env.client.post(
        f"/api/library/tracks/{tracks[1]['id']}/match", json={"content_id": "42"}
    )
    assert refused.status_code == 409
    assert "ignored" in refused.json()["message"]


def test_missing_remove_soft_deletes_via_mutate(tmp_path, monkeypatch):
    """G3: remove = soft-delete through mutate (fingerprint checked), no
    audio deletion; ownership is irrelevant and present-file rows are refused."""
    rows = [
        rb_row("1", file_missing=True),
        rb_row("2", file_missing=True, ownership="permanent_library"),
        rb_row("3"),  # file present
    ]
    env = make_env(tmp_path, rows=rows)
    deleted = []
    seen = {}

    @contextmanager
    def fake_mutate(
        db_path,
        backups_root,
        *,
        retention,
        expected_fingerprint=None,
        open_db,
        invalidate_cache=None,
        **kwargs,
    ):
        seen["fingerprint"] = expected_fingerprint
        yield "db"

    monkeypatch.setattr(api, "mutate", fake_mutate)
    monkeypatch.setattr(api, "soft_delete_content", lambda db, cid: deleted.append(cid))

    ok = env.client.post("/api/missing/collection/1/remove")
    assert ok.status_code == 200
    assert ok.json() == {"soft_deleted": "1"}
    assert deleted == ["1"]
    assert seen["fingerprint"] == env.cache.current_fingerprint

    assert env.client.post("/api/missing/collection/2/remove").status_code == 200
    assert deleted == ["1", "2"]
    assert env.client.post("/api/missing/collection/3/remove").status_code == 409
    assert env.client.post("/api/missing/collection/9/remove").status_code == 404


def test_missing_remove_blocked_is_423(tmp_path, monkeypatch):
    env = make_env(tmp_path, rows=[rb_row("1", file_missing=True)])

    def blocked(db_path):
        raise MutationBlockedError()

    monkeypatch.setattr(process_guard, "assert_mutation_ready", blocked)
    response = env.client.post("/api/missing/collection/1/remove")
    assert response.status_code == 423
    assert not env.deps.backups_root.exists()


def test_streaming_rows_never_missing_removable_or_acquirable(tmp_path):
    """A Spotify streaming row (file_missing=False from the snapshot) is
    invisible to the collection Missing scope: absent from the list (so
    the UI count self-corrects), remove refuses it, acquisition lookup
    refuses it as well: it is not a missing entry."""
    rows = [
        rb_row("1", file_missing=True),
        rb_row(
            "S",
            title=None,
            artist=None,
            file_path="spotify:track:4uLU6hMCjMI75M1A2tKUQC",
            spotify_track_id="4uLU6hMCjMI75M1A2tKUQC",
        ),
    ]
    env = make_env(tmp_path, rows=rows)
    entries = env.client.get("/api/missing/collection").json()["entries"]
    assert [e["content_id"] for e in entries] == ["1"]
    assert env.client.post("/api/missing/collection/S/remove").status_code == 409
    with pytest.raises(api.ConflictError):
        api._acquisition_entry(env.deps, "collection", "S")


def test_spotify_playlist_preview(tmp_path):
    """G5: read-only resolved preview for AddSourceModal."""
    payload = {
        "name": "Peak Time",
        "owner": {"display_name": "Adrien"},
        "items": {"total": 42},
        "images": [{"url": "https://i.scdn.co/image/x"}],
    }
    env = make_env(tmp_path, spotify_client=SimpleNamespace(get=lambda path: payload))
    body = env.client.get("/api/spotify/playlists/PL1/preview").json()
    assert body == {
        "name": "Peak Time",
        "owner": "Adrien",
        "tracks_total": 42,
        "image_url": "https://i.scdn.co/image/x",
    }

    payload["images"] = []
    assert (
        env.client.get("/api/spotify/playlists/PL1/preview").json()["image_url"] is None
    )


def test_spotify_playlist_preview_errors_map(tmp_path):
    from syncbox.spotify import SpotifyApiError

    not_connected = make_env(tmp_path)  # no client wired
    response = not_connected.client.get("/api/spotify/playlists/PL1/preview")
    assert response.status_code == 409
    assert response.json()["error"] == "spotify_not_connected"

    def raise_api_error(path):
        raise SpotifyApiError(404, "playlist not found or private")

    failing = make_env(
        tmp_path / "err", spotify_client=SimpleNamespace(get=raise_api_error)
    )
    response = failing.client.get("/api/spotify/playlists/PL1/preview")
    assert response.status_code == 502
    body = response.json()
    assert body["error"] == "spotify_api_error"
    assert body["status_code"] == 404


def test_spotify_playlists_walks_pages_and_maps(tmp_path):
    """R5: the picker list flattens the paginated /me/playlists walk."""
    page2 = {
        "items": [
            {
                "id": "PL2",
                "name": "Warmup",
                "owner": {"display_name": "Adrien"},
                "tracks": {"total": 7},
                "images": [],
            }
        ],
        "next": None,
    }
    page1 = {
        "items": [
            {
                "id": "PL1",
                "name": "Peak Time",
                "owner": {"display_name": "Adrien"},
                "items": {"total": 42},
                "images": [{"url": "https://i.scdn.co/image/x"}],
            },
            None,  # Spotify pads deleted playlists with nulls
        ],
        "next": "https://api.spotify.com/v1/me/playlists?offset=50&limit=50",
    }
    calls = []

    def fake_get(path):
        calls.append(path)
        return page1 if len(calls) == 1 else page2

    env = make_env(tmp_path, spotify_client=SimpleNamespace(get=fake_get))
    body = env.client.get("/api/spotify/playlists").json()
    assert [p["spotify_playlist_id"] for p in body["playlists"]] == ["PL1", "PL2"]
    assert body["playlists"][0]["image_url"] == "https://i.scdn.co/image/x"
    assert body["playlists"][1]["image_url"] is None
    assert body["playlists"][1]["tracks_total"] == 7
    # the second call follows the absolute `next` URL verbatim
    assert calls == ["/me/playlists?limit=50", page1["next"]]

    not_connected = make_env(tmp_path / "nc")
    response = not_connected.client.get("/api/spotify/playlists")
    assert response.status_code == 409
    assert response.json()["error"] == "spotify_not_connected"


def test_mytags_catalog(tmp_path, monkeypatch):
    """Owner-approved TagPicker catalog: names + parent category, sorted,
    category rows themselves excluded, nameless rows skipped."""

    class FakeRO:
        def execute(self, sql):
            class Cursor:
                def fetchall(_self):
                    return self._rows

            return Cursor()

        _rows: ClassVar = [
            (1, "Genre", "root"),
            (2, "Mainroom", 1),
            (3, "Situation", "root"),
            (4, "Wedding", 3),
            (5, "Melodic", 1),
            (6, None, 1),  # nameless -> skipped
            (7, "Orphan", 99),  # unknown parent -> category None
        ]

        def close(self):
            pass

    env = make_env(tmp_path)
    monkeypatch.setattr(api, "open_readonly", lambda path: FakeRO())
    body = env.client.get("/api/mytags").json()
    assert body["tags"] == [
        {"name": "Orphan", "category": None},
        {"name": "Mainroom", "category": "Genre"},
        {"name": "Melodic", "category": "Genre"},
        {"name": "Wedding", "category": "Situation"},
    ]

    env.deps.settings.update({"rekordbox_db_path": ""})
    assert env.client.get("/api/mytags").status_code == 400


def test_library_tracks_say_which_tags_rekordbox_still_lacks(tmp_path):
    env = make_env(tmp_path, rows=[rb_row("c1", tags=["Techno"]), rb_row("c2")])
    seed_source(
        env.conn,
        [
            {"spotify_track_id": "t1", "title": "Half", "status": "matched",
             "content_id": "c1", "tags": ["Techno", "Rock"]},
            {"spotify_track_id": "t2", "title": "Done before", "status": "imported",
             "content_id": "c2", "tags": ["Rock"]},
            {"spotify_track_id": "t3", "title": "Ignored", "status": "ignored",
             "content_id": "c2", "tags": ["Rock"]},
            {"spotify_track_id": "t4", "title": "Nowhere", "status": "new", "tags": ["Rock"]},
        ],
    )

    def missing_tags():
        tracks = env.client.get("/api/library/tracks").json()["tracks"]
        return {t["title"]: t["missing_tags"] for t in tracks}

    assert missing_tags() == {
        "Half": ["Rock"], "Done before": ["Rock"], "Ignored": [], "Nowhere": [],
    }

    def boom(storage_root):
        raise RuntimeError("snapshot unavailable")

    env.cache.get = boom  # an unreadable collection never hides the list
    assert set(map(tuple, missing_tags().values())) == {()}


def test_no_version_fits_makes_a_library_track_missing(tmp_path):
    """Version picker escape: conflict -> missing (match fields cleared);
    resolved rows are refused like re-match."""
    env = make_env(tmp_path)
    _source, tracks = seed_source(
        env.conn,
        [
            {
                "spotify_track_id": "t1",
                "title": "Alpha",
                "artist": "A",
                "status": "conflict",
                "content_id": "c9",
                "confidence": 80,
            },
            {
                "spotify_track_id": "t2",
                "title": "Beta",
                "artist": "B",
                "status": "ready",
            },
        ],
    )
    conflict, ready = tracks
    updated = env.client.post(
        f"/api/library/tracks/{conflict['id']}/match", json={"content_id": None}
    ).json()
    assert updated["status"] == "missing"
    assert updated["content_id"] is None
    assert updated["confidence"] is None

    refused = env.client.post(
        f"/api/library/tracks/{ready['id']}/match", json={"content_id": None}
    )
    assert refused.status_code == 409


def test_events_create_playlist_mode_imports_tracks(tmp_path):
    """Owner-approved: 'from playlist' mode fetches the playlist's tracks at
    creation through the D20 mapper; a Spotify failure creates NO event."""
    payload = {
        "items": {
            "items": [
                {
                    "item": {
                        "id": "trk1",
                        "name": "Innerbloom",
                        "artists": [{"name": "RÜFÜS DU SOL"}],
                        "duration_ms": 574_000,
                        "external_ids": {"isrc": "AUUM71500123"},
                        "type": "track",
                    }
                },
                {"item": {"id": None, "name": "unplayable"}},
            ],
            "next": None,
        }
    }
    env = make_env(tmp_path, spotify_client=SimpleNamespace(get=lambda path: payload))
    created = env.client.post(
        "/api/events", json={"name": "Wedding", "spotify_playlist_id": PLAYLIST_ID}
    )
    assert created.status_code == 201
    body = created.json()
    assert body["imported_tracks"] == 1
    detail = env.client.get(f"/api/events/{body['id']}").json()
    assert [t["title"] for t in detail["tracks"]] == ["Innerbloom"]
    assert detail["tracks"][0]["isrc"] == "AUUM71500123"

    # not connected -> 409 and no event row created
    bare = make_env(tmp_path / "nc")
    refused = bare.client.post(
        "/api/events", json={"name": "X", "spotify_playlist_id": PLAYLIST_ID}
    )
    assert refused.status_code == 409
    assert bare.client.get("/api/events").json()["events"] == []


# --- playlist refresh (event-playlist-refresh) -------------------------------------


def playlist_item(track_id, name="Song", artist="A", isrc=None):
    return {
        "item": {
            "id": track_id,
            "name": name,
            "artists": [{"name": artist}],
            "duration_ms": 200_000,
            "external_ids": {"isrc": isrc},
            "type": "track",
        }
    }


class FakePlaylistClient:
    """SpotifyClient.get() over a MUTABLE playlist, so a test can add and
    remove tracks between two refreshes."""

    def __init__(self, *items):
        self.items = list(items)
        self.fail = None

    def get(self, path):
        if self.fail is not None:
            raise self.fail
        if path.startswith("/tracks"):
            # Shared individual track resolution for a track added by link.
            i = path.rsplit("/", 1)[1]
            return {"id": i, "name": i.title(), "artists": []}
        return {"items": {"items": list(self.items), "next": None}}


def test_event_track_origin_is_recorded_at_every_creation_site(tmp_path):
    """0010: playlist import / hand entry / link / adoption are told apart,
    and 'adopted' is READ from the column, no longer inferred."""
    client = FakePlaylistClient(playlist_item("trk1", name="Imported"))
    env = make_env(tmp_path, spotify_client=client)
    event = env.client.post(
        "/api/events", json={"name": "Origins", "spotify_playlist_id": PLAYLIST_ID}
    ).json()
    typed = env.client.post(
        f"/api/events/{event['id']}/tracks", json={"title": "Typed"}
    ).json()
    env.client.post(
        f"/api/events/{event['id']}/tracks", json={"spotify_track_id": "linked"}
    )
    drop_file(event, "Zzz Unrelated.mp3")
    env.client.post(f"/api/events/{event['id']}/claim")
    # the old inference's false positive: a HAND-TYPED row that later claimed
    # a staged file used to read back as 'adopted'.
    env.conn.execute(
        "UPDATE event_tracks SET staging_file_path = '/tmp/typed.mp3', "
        "status = 'ready' WHERE id = ?",
        (typed["id"],),
    )

    tracks = env.client.get(f"/api/events/{event['id']}").json()["tracks"]
    assert {t["title"]: t["origin"] for t in tracks} == {
        "Imported": "playlist",
        "Typed": "manual",
        "Linked": "manual",
        "Zzz Unrelated.mp3": "adopted",
    }
    # the derived flag now follows the column, not the old inference
    assert [t["title"] for t in tracks if t["adopted"]] == ["Zzz Unrelated.mp3"]


def test_events_refresh_reconciles_with_the_playlist(tmp_path):
    """5.1 + 3.2: added / updated / removed counts, and a departure moves
    neither the +n badge nor the applied status."""
    client = FakePlaylistClient(
        playlist_item("stay", name="Stay"), playlist_item("gone", name="Gone")
    )
    env = make_env(tmp_path, spotify_client=client)
    event = env.client.post(
        "/api/events", json={"name": "Jo Helo", "spotify_playlist_id": PLAYLIST_ID}
    ).json()
    env.conn.execute(
        "UPDATE events SET status = 'applied' WHERE id = ?", (event["id"],)
    )
    env.conn.execute("UPDATE event_tracks SET status = 'applied'")

    # an untouched playlist reports nothing changed: 'updated' counts the rows
    # whose metadata actually moved, never every survivor (the UI reads
    # added + updated + removed == 0 as "nothing changed").
    assert env.client.post(f"/api/events/{event['id']}/refresh").json() == {
        "added": 0, "updated": 0, "removed": 0, "changes": [], "set_aside": 0}

    client.items = [playlist_item("stay", name="Renamed"), playlist_item("fresh")]
    result = env.client.post(f"/api/events/{event['id']}/refresh")

    assert result.status_code == 200
    told = result.json()
    assert (told["added"], told["updated"], told["removed"]) == (1, 1, 1)
    tracks = {
        t["spotify_track_id"]: t
        for t in env.client.get(f"/api/events/{event['id']}").json()["tracks"]
    }
    assert tracks["stay"]["title"] == "Renamed"
    assert tracks["gone"]["status"] == "removed_upstream"
    assert tracks["gone"]["prior_status"] == "applied"
    assert tracks["fresh"]["origin"] == "playlist"
    # each count comes with its rows, and with what a title was called before
    assert {c["track_id"]: (c["kind"], (c["was"] or {}).get("title")) for c in told["changes"]} == {
        tracks["stay"]["id"]: ("updated", "Stay"),
        tracks["gone"]["id"]: ("removed", None),
        tracks["fresh"]["id"]: ("added", None),
    }

    card = env.client.get("/api/events").json()["events"][0]
    # the departure is its own signal, beside "stay" and "fresh"
    assert sum(card["counts"].values()) == 3
    assert card["counts"]["removed_upstream"] == 1
    assert card["status"] == "applied"


def test_events_refresh_refuses_a_manual_event(tmp_path):
    env = make_env(tmp_path, spotify_client=FakePlaylistClient())
    event = env.client.post(
        "/api/events", json={"name": "Party", "manual": True}
    ).json()

    refused = env.client.post(f"/api/events/{event['id']}/refresh")

    assert refused.status_code == 409
    assert "no Spotify playlist" in refused.json()["message"]
    assert env.client.post("/api/events/999/refresh").status_code == 404


def test_events_refresh_spotify_failure_changes_nothing(tmp_path):
    """5.3: the fetch precedes every write, so a failure is a strict no-op."""
    client = FakePlaylistClient(playlist_item("t1"), playlist_item("t2"))
    env = make_env(tmp_path, spotify_client=client)
    event = env.client.post(
        "/api/events", json={"name": "Gig", "spotify_playlist_id": PLAYLIST_ID}
    ).json()
    before = env.client.get(f"/api/events/{event['id']}").json()["tracks"]

    client.fail = spotify.SpotifyApiError(502, "upstream is down")
    failed = env.client.post(f"/api/events/{event['id']}/refresh")

    assert failed.status_code >= 400
    assert env.client.get(f"/api/events/{event['id']}").json()["tracks"] == before


def test_events_refresh_runs_with_rekordbox_open(tmp_path, monkeypatch):
    """5.4: no _require_rekordbox and no mutate() - app DB + Spotify only."""
    client = FakePlaylistClient(playlist_item("t1"))
    env = make_env(tmp_path, spotify_client=client)
    event = env.client.post(
        "/api/events", json={"name": "Gig", "spotify_playlist_id": PLAYLIST_ID}
    ).json()

    def blocked(_db_path):
        raise MutationBlockedError()

    monkeypatch.setattr(process_guard, "assert_mutation_ready", blocked)
    env.deps.settings.update({"rekordbox_db_path": ""})
    client.items = [playlist_item("t1"), playlist_item("t2")]
    response = env.client.post(f"/api/events/{event['id']}/refresh")

    assert response.status_code == 200
    assert response.json()["added"] == 1
    assert not env.deps.backups_root.exists()


def test_a_refused_playlist_track_stays_out_when_the_playlist_is_read_again(tmp_path):
    """It used to be deleted, and the next reading brought it right back."""
    client = FakePlaylistClient(playlist_item("no"), playlist_item("yes"))
    env = make_env(tmp_path, spotify_client=client)
    event = env.client.post(
        "/api/events", json={"name": "Gig", "spotify_playlist_id": PLAYLIST_ID}
    ).json()
    url = f"/api/events/{event['id']}"
    refused = next(
        t for t in env.client.get(url).json()["tracks"] if t["spotify_track_id"] == "no"
    )
    assert env.client.delete(f"{url}/tracks/{refused['id']}").status_code == 200

    told = env.client.post(f"{url}/refresh").json()
    assert (told["added"], told["changes"], told["set_aside"]) == (0, [], 1)
    rows = {t["spotify_track_id"]: t["status"] for t in env.client.get(url).json()["tracks"]}
    assert rows == {"no": "ignored", "yes": "missing"}
    # and it can still be taken back
    assert env.client.post(f"{url}/tracks/{refused['id']}/restore").status_code == 200


def test_event_track_keep_clears_the_departure_for_good(tmp_path):
    """5.5: keep restores prior_status and turns the row 'manual', so the
    NEXT refresh does not signal it a second time."""
    client = FakePlaylistClient(playlist_item("gone"))
    env = make_env(tmp_path, spotify_client=client)
    event = env.client.post(
        "/api/events", json={"name": "Gig", "spotify_playlist_id": PLAYLIST_ID}
    ).json()
    track = env.client.get(f"/api/events/{event['id']}").json()["tracks"][0]
    client.items = []
    assert env.client.post(f"/api/events/{event['id']}/refresh").json()["removed"] == 1

    kept = env.client.post(
        f"/api/events/{event['id']}/tracks/{track['id']}/keep"
    )
    assert kept.status_code == 200
    assert kept.json()["status"] == "missing"
    assert kept.json()["prior_status"] is None
    assert kept.json()["origin"] == "manual"

    assert env.client.post(f"/api/events/{event['id']}/refresh").json() == {
        "added": 0, "updated": 0, "removed": 0, "changes": [], "set_aside": 0}
    row = env.client.get(f"/api/events/{event['id']}").json()["tracks"][0]
    assert row["status"] == "missing"
    # a row that never left the playlist cannot be kept
    refused = env.client.post(f"/api/events/{event['id']}/tracks/{track['id']}/keep")
    assert refused.status_code == 409
    assert (
        env.client.post(f"/api/events/{event['id']}/tracks/9999/keep").status_code
        == 404
    )


def test_event_track_remove_guards_imported(tmp_path):
    env = make_env(tmp_path)
    event = env.client.post(
        "/api/events", json={"name": "Party", "manual": True}
    ).json()
    track = env.client.post(
        f"/api/events/{event['id']}/tracks", json={"title": "Oops", "artist": "Bad"}
    ).json()

    removed = env.client.delete(f"/api/events/{event['id']}/tracks/{track['id']}")
    assert removed.status_code == 200
    assert env.client.get(f"/api/events/{event['id']}").json()["tracks"] == []

    kept = env.client.post(
        f"/api/events/{event['id']}/tracks", json={"title": "Keep"}
    ).json()
    # 'applied' is the status the apply pipeline actually writes — the guard
    # used to check 'imported' (library vocabulary) and never fired
    env.conn.execute(
        "UPDATE event_tracks SET status = 'applied' WHERE id = ?", (kept["id"],)
    )
    refused = env.client.delete(f"/api/events/{event['id']}/tracks/{kept['id']}")
    assert refused.status_code == 409
    assert (
        env.client.delete(f"/api/events/{event['id']}/tracks/9999").status_code == 404
    )


# --- export/import (5.10 transfer) ---------------------------------------------------


def test_settings_export_import_roundtrip(tmp_path):
    env = make_env(tmp_path)
    env.deps.settings.update({"language": "fr", "backup_retention": 7})
    dest = tmp_path / "syncbox-settings.json"

    exported = env.client.post("/api/settings/export", json={"path": str(dest)})
    assert exported.status_code == 200
    payload = json.loads(dest.read_text(encoding="utf-8"))
    assert payload["kind"] == "syncbox-settings"
    assert payload["settings"]["language"] == "fr"
    # tokens are NOT settings (3.6): nothing secret-shaped in the file
    assert set(payload["settings"]) == set(env.deps.settings.all())

    env.deps.settings.update({"language": "en", "backup_retention": 3})
    imported = env.client.post("/api/settings/import", json={"path": str(dest)})
    assert imported.status_code == 200
    assert imported.json()["skipped"] == {}
    assert env.deps.settings.get("language") == "fr"
    assert env.deps.settings.get("backup_retention") == 7


def test_exports_and_logs_exclude_encrypted_oauth_tokens(tmp_path):
    sentinel = "SYNCBOX-PHASE6-OAUTH-SENTINEL-DO-NOT-EXPORT"
    secrets = SecretsStore(tmp_path / "secrets")
    secrets.set(ACCESS_TOKEN, sentinel)
    secrets.set(REFRESH_TOKEN, f"{sentinel}-refresh")
    auth = SpotifyAuth(lambda: "client-id", secrets)
    env = make_env(tmp_path / "app", spotify_auth=auth)

    settings = tmp_path / "settings.json"
    data = tmp_path / "data.db"
    assert (
        env.client.post(
            "/api/settings/export", json={"path": str(settings)}
        ).status_code
        == 200
    )
    assert (
        env.client.post("/api/data/export", json={"path": str(data)}).status_code == 200
    )

    assert sentinel.encode() not in settings.read_bytes()
    assert sentinel.encode() not in data.read_bytes()
    if env.deps.log_path.exists():
        assert sentinel.encode() not in env.deps.log_path.read_bytes()
    assert secrets.get(ACCESS_TOKEN) == sentinel
    secrets.close()


def test_settings_import_skips_bad_paths_and_unknown_keys(tmp_path):
    env = make_env(tmp_path)
    source = tmp_path / "foreign-settings.json"
    source.write_text(
        json.dumps(
            {
                "kind": "syncbox-settings",
                "version": 1,
                "settings": {
                    "language": "fr",
                    "storage_root": "/does/not/exist/here",
                    "bogus_key": 1,
                },
            }
        ),
        encoding="utf-8",
    )
    before_root = env.deps.settings.get("storage_root")

    response = env.client.post("/api/settings/import", json={"path": str(source)})
    assert response.status_code == 200
    body = response.json()
    assert body["applied"] == ["language"]
    assert set(body["skipped"]) == {"storage_root", "bogus_key"}
    assert env.deps.settings.get("language") == "fr"
    assert env.deps.settings.get("storage_root") == before_root  # untouched


def test_settings_import_rejects_foreign_file(tmp_path):
    env = make_env(tmp_path)
    not_ours = tmp_path / "random.json"
    not_ours.write_text('{"hello": "world"}', encoding="utf-8")
    assert (
        env.client.post(
            "/api/settings/import", json={"path": str(not_ours)}
        ).status_code
        == 400
    )
    assert (
        env.client.post(
            "/api/settings/import", json={"path": str(tmp_path / "absent.json")}
        ).status_code
        == 404
    )


def inspected_import(client, source):
    body = {"path": str(source)}
    checked = client.post("/api/data/inspect", json=body)
    assert checked.status_code == 200, checked.text
    return {**body, "sha256": checked.json()["sha256"]}


def test_data_export_import_roundtrip_swaps_live_connection(tmp_path):
    env = make_env(tmp_path)
    env.deps.settings.update({"language": "fr"})
    dest = tmp_path / "syncbox-data.db"

    exported = env.client.post("/api/data/export", json={"path": str(dest)})
    assert exported.status_code == 200
    assert dest.is_file()

    # export refuses to clobber without the explicit flag (no silent clobber)
    refused = env.client.post("/api/data/export", json={"path": str(dest)})
    assert refused.status_code == 400
    assert (
        env.client.post(
            "/api/data/export", json={"path": str(dest), "overwrite": True}
        ).status_code
        == 200
    )

    env.deps.settings.update({"language": "en"})
    imported = env.client.post("/api/data/import", json=inspected_import(env.client, dest))
    assert imported.status_code == 200
    assert imported.json()["backup"]  # pre-import safety backup was taken
    # the swapped connection serves follow-up requests with the imported data
    assert env.client.get("/api/settings").json()["language"] == "fr"


def test_data_import_rejects_non_syncbox_files(tmp_path):
    import sqlite3 as sqlite3_mod

    env = make_env(tmp_path)
    before = env.deps.settings.all()

    garbage = tmp_path / "garbage.db"
    garbage.write_bytes(b"not a database at all")
    assert (
        env.client.post("/api/data/import", json={"path": str(garbage)}).status_code
        == 400
    )

    foreign = tmp_path / "foreign.db"
    with sqlite3_mod.connect(foreign) as conn:
        conn.execute("CREATE TABLE unrelated (x)")
    assert (
        env.client.post("/api/data/import", json={"path": str(foreign)}).status_code
        == 400
    )
    # the live DB survived both refusals untouched
    assert env.client.get("/api/settings").json() == before


def test_transfer_paths_must_be_absolute_and_live_db_cannot_import_itself(tmp_path):
    env = make_env(tmp_path)
    before = env.deps.settings.all()

    relative = env.client.post("/api/data/export", json={"path": "relative.db"})
    assert relative.status_code == 400
    assert "absolute" in relative.json()["message"]

    live = env.client.post("/api/data/import", json={"path": str(env.deps.app_db_path)})
    assert live.status_code == 400
    assert live.json()["message"] == "data_file_live"
    assert env.client.get("/api/settings").json() == before


@pytest.mark.parametrize("operation", ["apply", "reapply"])
def test_event_apply_failure_finishes_progress_and_allows_retry(tmp_path, monkeypatch, operation):
    env = make_env(tmp_path)
    event = env.client.post("/api/events", json={"name": "Gig"}).json()
    received = []
    real_publish = env.deps.bus.publish

    async def record(kind, payload):
        received.append((kind, payload))
        await real_publish(kind, payload)

    attempts = 0

    def apply(*args, **kwargs):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise StaleSnapshotError("Changed since preview")
        return {"noop": False, "applied": 1}

    monkeypatch.setattr(env.deps.bus, "publish", record)
    monkeypatch.setattr(api.events_service, "apply_event", apply)
    path = f"/api/events/{event['id']}/{operation}"
    body = {"review": reviewed(event)}
    failed = env.client.post(path, json=body)
    assert failed.status_code == 409
    assert failed.json()["error"] == "stale_snapshot"
    assert [kind for kind, _ in received] == ["job.progress", "job.done"]
    start, done = [payload for _, payload in received]
    assert start["job"] == done["job"] and start["kind"] == done["kind"]
    assert done["status"] == "failed" and "error" not in done
    assert env.client.post(path, json=body).status_code == 200
    assert received[-1][0] == "job.done"
    assert received[-1][1]["applied"] == 1
    assert received[-1][1]["job"] != start["job"]
