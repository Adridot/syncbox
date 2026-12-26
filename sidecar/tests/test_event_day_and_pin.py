"""The day of an event and its pin (0017), and the demo nights the interface
tests share with the engine."""

import sys
import time
from pathlib import Path
from unittest.mock import Mock

import pytest
from starlette.testclient import TestClient
from test_api import make_env, rb_row

from syncbox import api, appdb

sys.path.insert(0, str(Path(__file__).parent / "demo"))
import server as demo  # noqa: E402


def test_an_event_takes_a_day_at_creation_and_changes_it_after_an_apply(tmp_path):
    env = make_env(tmp_path)
    event = env.client.post("/api/events", json={"name": "Gig", "held_on": "2026-12-28"}).json()
    assert (event["held_on"], event["pinned"]) == ("2026-12-28", 0)
    env.conn.execute("UPDATE events SET status = 'applied', applied_at = 'x'")

    path = f"/api/events/{event['id']}"
    changed = env.client.patch(path, json={"held_on": "2026-12-30", "pinned": True}).json()
    assert (changed["held_on"], changed["pinned"], changed["name"]) == ("2026-12-30", 1, "Gig")
    assert env.client.patch(path, json={"held_on": ""}).json()["held_on"] is None
    # the name is a MyTag and a playlist by now
    assert env.client.patch(path, json={"name": "Other", "pinned": False}).status_code == 409
    assert env.client.get("/api/events").json()["events"][0]["pinned"] == 1


@pytest.mark.parametrize("body", [
    {}, {"held_on": "28/12/2026"}, {"held_on": "20261228"}, {"held_on": "2026-02-29"},
    {"held_on": 3}, {"held_on": False}, {"held_on": []}, {"pinned": 1},
])
def test_a_wrong_day_or_pin_changes_nothing(tmp_path, body):
    env = make_env(tmp_path)
    event = env.client.post("/api/events", json={"name": "Gig", "held_on": "2026-12-28"}).json()
    assert env.client.patch(f"/api/events/{event['id']}", json=body).status_code == 400
    assert env.client.get("/api/events").json()["events"][0]["held_on"] == "2026-12-28"


def test_a_refused_creation_says_which_reason_and_leaves_no_folder(tmp_path):
    env = make_env(tmp_path)
    env.client.post("/api/events", json={"name": "Gig"})
    taken = env.client.post("/api/events", json={"name": " gig "})
    assert (taken.status_code, taken.json()["error"]) == (400, "event_name_taken")
    assert env.client.post("/api/events", json={"name": "B", "held_on": "soon"}).status_code == 400
    assert [folder.name for folder in (env.storage / "_syncbox" / "events").iterdir()] == ["gig"]


def test_an_existing_event_is_given_no_day(tmp_path):
    conn = appdb.connect(tmp_path / "old.db")
    scripts = appdb._scripts()
    for version, _, sql in scripts[:16]:
        for statement in appdb._statements(sql):
            conn.execute(statement)
        conn.execute(f"PRAGMA user_version = {version}")
    conn.execute("INSERT INTO events (name, slug, default_tag) VALUES ('Old', 'old', 'Old')")
    appdb.migrate(conn)
    assert tuple(conn.execute("SELECT name, held_on, pinned FROM events").fetchone()) == ("Old", None, 0)


def test_a_folder_that_went_away_is_reported_and_comes_back(tmp_path):
    env = make_env(tmp_path)
    missing = lambda: env.client.get("/api/status").json()["unavailable_paths"]  # noqa: E731
    assert missing() == []
    env.storage.rename(tmp_path / "unplugged")
    env.db_file.unlink()
    assert missing() == ["storage_root", "rekordbox_db_path"]
    (tmp_path / "unplugged").rename(env.storage)
    assert missing() == ["rekordbox_db_path"]


def test_the_demo_nights_go_through_the_real_engine(tmp_path):
    client = TestClient(api.build_app(demo.deps_in(tmp_path)), base_url="http://127.0.0.1")
    events = client.get("/api/events").json()["events"]
    assert [(e["name"], e["held_on"], e["pinned"], e["counts"]) for e in events] == [
        ("Maud & Léo", "2026-12-28", 1, {"ambiguous": 1, "applied": 40}),
        ("Club Atlas", "2026-12-23", 0, {"ambiguous": 1, "applied": 54, "missing": 1}),
        ("Studio 17", "2026-12-31", 0, {"applied": 55, "missing": 2}),
    ]
    # opening the night runs the matcher: Mirage still waits for an answer
    tracks = client.post("/api/events/1/match").json()["tracks"]
    mirage = tracks[37]
    assert (mirage["title"], mirage["status"]) == ("Mirage", "ambiguous")
    assert mirage["matched_version"] is None
    path = f"/api/events/1/tracks/{mirage['id']}"
    response = client.get(f"{path}/candidates").json()
    assert response["other_requests"] == [{"name": "Club Atlas", "position": 2}]
    offered = response["candidates"]
    assert {one["content_id"] for one in offered} == {
        "mirage-radio", "mirage-club", "mirage-long"
    }
    # what Rekordbox does not say stays unknown
    assert all(one["file_path"] == f"/demo/{one['content_id']}.flac" for one in offered)
    assert {one["content_id"]: (one["analysed"], one["format"]) for one in offered} == {
        "mirage-radio": (True, "FLAC"), "mirage-club": (False, "FLAC"), "mirage-long": (None, "FLAC"),
    }

    # the answer is for this night only
    chosen = client.post(f"{path}/match", json={"content_id": "mirage-long"}).json()
    assert chosen["matched_version"] == {
        "title": "Mirage (Extended Mix)", "artist": "Nora Venn", "duration_ms": 375_000
    }
    assert chosen["duplicate_title"] is None
    reopened = client.get("/api/events/1").json()["tracks"][37]
    assert reopened["matched_version"] == chosen["matched_version"]
    assert (reopened["title"], reopened["duration_ms"]) == ("Mirage", 268_000)
    counts = [event["counts"] for event in client.get("/api/events").json()["events"]]
    assert counts[0] == {"applied": 40, "matched": 1}
    assert counts[1] == {"ambiguous": 1, "applied": 54, "missing": 1}


def test_two_links_two_downloads_and_only_the_failed_one_again(tmp_path, monkeypatch):
    monkeypatch.setattr(demo, "DOWNLOAD_SECONDS", 0)
    monkeypatch.setattr(api.acquisition, "component_status", lambda data_dir: {
        "installed": True, "capabilities": ["exact_deezer_item"],
    })

    def until(read, met):
        deadline = time.monotonic() + 15
        while not met(value := read()):
            assert time.monotonic() < deadline, value
            time.sleep(0.02)
        return value

    deps = demo.deps_in(tmp_path, downloads=True)
    client = TestClient(api.build_app(deps), base_url="http://127.0.0.1")
    workers = [api.LinkImportWorker(deps), api.AcquisitionWorker(deps)]
    for worker in workers:
        worker.start()
    try:
        before = client.get("/api/events/2").json()["tracks"]
        root = "/api/events/1/link-imports"
        for n in (1001, 1002):
            link = {"url": f"https://www.deezer.com/track/{n}", "request_token": f"token-{n}"}
            started = client.post(root, json=link).json()["id"]
            ready = until(lambda: client.get(f"{root}/{started}").json(), lambda r: r["state"] == "ready")
            keys = [entry["entry_key"] for entry in ready["manifest"]["entries"]]
            commit = {"selected_keys": keys, "readd_keys": []}
            assert client.post(f"{root}/{started}/commit", json=commit).json()["added"] == 1
        added = client.get("/api/events/1").json()["tracks"][-2:]
        assert [track["title"] for track in added] == ["Riviera", "Ondes"]

        def download(tracks):
            items = [{"scope": "event", "row_id": track["id"]} for track in tracks]
            assert client.post("/api/acquisition/jobs/batch", json={"items": items}).status_code < 300
            return until(
                lambda: client.get("/api/acquisition/jobs").json(), lambda jobs: not jobs["active"]
            )["recent"]

        assert [job["status"] for job in download(added)] == ["failed", "downloaded"]
        riviera = client.get("/api/events/1").json()["tracks"][-2]
        assert client.get(f"/api/events/1/tracks/{riviera['id']}/facts").json()["file"] is True

        jobs = download(added[1:])
        assert [(job["title"], job["status"]) for job in jobs] == [
            ("Ondes", "downloaded"), ("Ondes", "failed"), ("Riviera", "downloaded"),
        ]
        tracks = client.get("/api/events/1").json()["tracks"]
        assert [track["status"] for track in tracks[-2:]] == ["ready", "ready"]
        assert tracks[-2] == riviera
        assert client.get("/api/events/2").json()["tracks"] == before
    finally:
        for worker in workers:
            worker.stop()


def test_manual_versions_keep_long_edits_and_the_current_pick_ahead_of_lookalikes(tmp_path):
    song = {"title": "Mirage", "artist": "Nora Venn", "duration_ms": 268_000}
    rows = [
        rb_row(i, title="Mirage", artist=f"Other artist {i}", duration_ms=268_000)
        for i in range(12)
    ]
    rows.extend([
        rb_row("stream", **song, spotify_track_id="spotify"),
        rb_row("gone", **song, file_missing=True),
        rb_row("radio", **song),
        rb_row("club", title="Mirage (Club Mix)", artist="Nora Venn", duration_ms=276_000),
        rb_row("long", title="Miráge (Extended Mix)", artist="Nora Venn", duration_ms=375_000),
        rb_row("current", title="Different metadata", duration_ms=420_000),
    ])
    env = make_env(tmp_path, rows=rows)
    event = env.client.post("/api/events", json={"name": "Gig"}).json()
    path = f"/api/events/{event['id']}"
    track_id = env.conn.execute(
        "INSERT INTO event_tracks (event_id, title, artist, duration_ms, status)"
        " VALUES (?, 'Mirage', 'Nora Venn', 268000, 'missing')",
        (event["id"],),
    ).lastrowid
    track = env.client.post(f"{path}/match").json()["tracks"][0]
    assert track["status"] == "ambiguous"
    base = f"{path}/tracks/{track_id}"
    offered = env.client.get(f"{base}/candidates").json()["candidates"]
    assert len(offered) == 10
    assert [row["content_id"] for row in offered if row["same_title_artist"]] == [
        "radio", "club", "long"
    ]
    assert offered[2]["confidence"] == 0
    # A user choice survives even with completely different metadata.
    env.client.post(f"{base}/match", json={"content_id": "current"})
    current = env.client.get(f"{base}/candidates").json()["candidates"][0]
    assert (current["content_id"], current["same_title_artist"]) == ("current", False)


@pytest.mark.parametrize(("title", "artist"), [("Mirage", None), ("(Intro)", "Nora Venn")])
def test_missing_normalized_title_or_artist_never_implies_a_shared_version(tmp_path, title, artist):
    env = make_env(tmp_path, rows=[rb_row("1", title=title, artist=artist)])
    event = env.client.post("/api/events", json={"name": "Gig"}).json()
    path = f"/api/events/{event['id']}/tracks"
    track = env.client.post(path, json={"title": title, "artist": artist}).json()
    offered = env.client.get(f"{path}/{track['id']}/candidates").json()["candidates"]
    assert offered[0]["same_title_artist"] is False


def test_an_applied_choice_keeps_its_label_without_replacing_the_request(tmp_path):
    deps = demo.deps_in(tmp_path)
    client = TestClient(api.build_app(deps), base_url="http://127.0.0.1")
    path = "/api/events/1"
    client.post(f"{path}/tracks/38/match", json={"content_id": "mirage-long"}).raise_for_status()
    deps.conn.execute("UPDATE event_tracks SET status = 'applied' WHERE id = 38")
    track = client.get(path).json()["tracks"][37]
    assert track["title"] == "Mirage"
    assert track["matched_version"]["duration_ms"] == 375_000
    assert not track["duplicates_collection"]


def test_event_display_reads_one_snapshot_only_for_matches(tmp_path, monkeypatch):
    env = make_env(tmp_path, rows=[rb_row("1"), rb_row("2")])
    event = env.client.post("/api/events", json={"name": "Gig"}).json()
    path = f"/api/events/{event['id']}"
    env.conn.executemany(
        "INSERT INTO event_tracks (event_id, content_id, status) VALUES (?, ?, 'ambiguous')",
        [(event["id"], "1"), (event["id"], "2")],
    )
    snapshot = Mock(wraps=env.cache.get)
    monkeypatch.setattr(env.cache, "get", snapshot)
    env.client.get(path)
    snapshot.assert_not_called()
    env.conn.execute("UPDATE event_tracks SET status = 'matched'")
    tracks = env.client.get(path).json()["tracks"]
    snapshot.assert_called_once()
    assert [t["matched_version"]["title"] for t in tracks] == ["Track 1", "Track 2"]
    snapshot.side_effect = OSError("Collection unavailable")
    tracks = env.client.get(path).json()["tracks"]
    assert all(t["matched_version"] is None for t in tracks)
