"""The day of an event and its pin (0017), and the demo nights the interface
tests share with the engine."""

import sys
from pathlib import Path

import pytest
from starlette.testclient import TestClient
from test_api import make_env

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


@pytest.mark.parametrize("body", [{}, {"held_on": "28/12/2026"}, {"held_on": 3}, {"pinned": 1}])
def test_a_wrong_day_or_pin_changes_nothing(tmp_path, body):
    env = make_env(tmp_path)
    event = env.client.post("/api/events", json={"name": "Gig"}).json()
    assert env.client.patch(f"/api/events/{event['id']}", json=body).status_code == 400
    assert env.client.get("/api/events").json()["events"][0]["held_on"] is None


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
    client = TestClient(api.build_app(demo.deps_in(tmp_path)))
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
    path = f"/api/events/1/tracks/{mirage['id']}"
    offered = client.get(f"{path}/candidates").json()["candidates"]
    assert {one["content_id"] for one in offered} == {
        "mirage-radio", "mirage-club", "mirage-long"
    }

    # the answer is for this night only
    client.post(f"{path}/match", json={"content_id": "mirage-long"})
    counts = [event["counts"] for event in client.get("/api/events").json()["events"]]
    assert counts[0] == {"applied": 40, "matched": 1}
    assert counts[1] == {"ambiguous": 1, "applied": 54, "missing": 1}
