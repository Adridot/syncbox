"""The reference case of sending an event, on the demo nights and a disposable
collection: three tracks reviewed, one lost, a new plan, and nothing twice."""

import re
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from demo import server as demo
from pyrekordbox.masterdb.registry import RekordboxAgentRegistry
from sqlalchemy import event as sqlalchemy_event
from starlette.testclient import TestClient

from syncbox import api, events_service, library_service, repos
from syncbox.safety import process_guard

ROOT = "/api/events/1"


def _tagged(collection):
    with closing(sqlite3.connect(collection)) as db:
        return db.execute(
            "SELECT p.Name, t.Name, c.Title FROM djmdSongMyTag s "
            "JOIN djmdMyTag t ON t.ID = s.MyTagID JOIN djmdMyTag p ON p.ID = t.ParentID "
            "JOIN djmdContent c ON c.ID = s.ContentID ORDER BY c.Title"
        ).fetchall()


def _three_ready(tmp_path, monkeypatch):
    """Mirage chosen, Riviera and Ondes downloaded, on a collection of its own."""
    monkeypatch.setattr(process_guard, "is_rekordbox_running", lambda: False)
    monkeypatch.setattr(RekordboxAgentRegistry, "__enabled__", True)  # restored afterwards
    deps = demo.deps_in(tmp_path, writable=True)
    collection = tmp_path / "collection.db"
    demo.use_collection(collection, patch=monkeypatch.setattr)
    client = TestClient(api.build_app(deps), base_url="http://127.0.0.1")
    event = client.get(ROOT).json()
    audio = Path(event["staging_dir"]) / "audio"
    mirage = next(t for t in event["tracks"] if t["title"] == "Mirage")
    assert client.post(f"{ROOT}/tracks/{mirage['id']}/match", json={"content_id": "mirage-long"}).status_code == 200
    for title in ("Riviera", "Ondes"):
        client.post(f"{ROOT}/tracks", json={"title": title, "artist": "Lumen"})
        demo.silent_file(audio / f"Lumen - {title}.wav")
    client.post(f"{ROOT}/claim")
    return deps, collection, client, audio


def _review(client):
    now = client.get(ROOT).json()
    return {**{key: now[key] for key in ("name", "default_tag", "created_at")}, "tracks": [
        {key: t[key] for key in ("id", "status", "content_id", "staging_file_path", "review_identity")}
        for t in now["tracks"] if t["status"] in ("matched", "ready")
    ]}


def _send(client, plan):
    return client.post(f"{ROOT}/reapply", json={"review": plan})


def _cut(monkeypatch, module, request):
    """Make a request whose write is cut right after Rekordbox took it."""
    write = module.open_rekordbox

    def cut(path, **_):
        session = write(path)

        def stop(_):
            raise RuntimeError("cut after the commit")

        sqlalchemy_event.listen(session, "after_commit", stop)
        return session

    with monkeypatch.context() as once:
        once.setattr(module, "open_rekordbox", cut)
        refused = request().json()
    # its own code: "nothing was done" would be a lie, Rekordbox has it all
    assert (refused["error"], refused["message"]) == ("link_recovery_required", "link_write_interrupted")


def _cut_send(tmp_path, monkeypatch):
    deps, collection, client, audio = _three_ready(tmp_path, monkeypatch)
    _cut(monkeypatch, events_service, lambda: _send(client, _review(client)))
    assert len(_tagged(collection)) == 3
    return deps, collection, client, audio


def _accept(client, seen, right):
    return client.post("/api/doctor/links/accept", json={
        "token": seen["token"], "choices": {row["id"]: right for row in seen["rows"]}})


def _pending_tracks(client):
    return {t["title"]: (t["status"], t["content_id"], t["staging_file_path"])
            for t in client.get(ROOT).json()["tracks"] if t["status"] != "applied"}


def test_an_unplugged_drive_changes_no_track_and_the_send_works_once_it_is_back(tmp_path, monkeypatch):
    deps, collection, client, _ = _three_ready(tmp_path, monkeypatch)
    plan, before = _review(client), _pending_tracks(client)
    music = tmp_path / "music"
    away = music.rename(tmp_path / "away")
    deps.cache().invalidate()  # as when Syncbox starts without the drive
    client.get(f"{ROOT}/unlisted")  # reads the collection, where every file is now missing
    assert client.post(f"{ROOT}/claim").status_code == 200
    for refused in (client.post(f"{ROOT}/match"), _send(client, plan)):
        assert (refused.status_code, refused.json()["message"]) == (409, "storage_unavailable")
    assert _pending_tracks(client) == before
    away.rename(music)
    assert _send(client, plan).json()["applied"] == 3
    assert len(_tagged(collection)) == 3
    deps.conn.close()


def test_a_music_folder_that_is_gone_leaves_a_way_out(tmp_path, monkeypatch):
    deps, _, client, _ = _cut_send(tmp_path, monkeypatch)
    moved = (tmp_path / "music").rename(tmp_path / "MUSIC 1")
    assert client.post("/api/doctor/links/recover").json() == {"status": "blocked"}
    assert client.get("/api/status").json()["link_recovery"]["reason"] == "audio_unavailable"
    settings = {"storage_root": str(moved)}
    assert client.put("/api/settings", json=settings).status_code == 409
    seen = client.get("/api/doctor/links/review").json()
    assert {(row["state"], row["found"]["file_missing"]) for row in seen["rows"]} == {("applied", True)}
    assert _accept(client, seen, True).json() == {"status": "accepted"}
    assert client.put("/api/settings", json=settings).status_code == 200
    deps.conn.close()


def test_without_the_collection_the_review_says_nothing_of_what_was_written(tmp_path, monkeypatch):
    deps, collection, client, _ = _cut_send(tmp_path, monkeypatch)
    collection.rename(tmp_path / "elsewhere.db")
    refused = client.get("/api/doctor/links/review")
    assert (refused.status_code, refused.json()["message"]) == (409, "link_collection_unavailable")
    deps.conn.close()


def test_a_collection_that_moved_is_shown_again_and_the_write_is_proven(tmp_path, monkeypatch):
    deps, collection, client, _ = _cut_send(tmp_path, monkeypatch)
    moved, wrong = tmp_path / "moved.db", tmp_path / "wrong.db"
    wrong.write_bytes(b"another")

    def show(path, **more):
        return client.put("/api/settings", json={"rekordbox_db_path": str(path), **more}).status_code

    collection.rename(moved)
    assert show(moved, language="fr") == 409
    assert show(wrong) == 200
    assert client.post("/api/doctor/links/recover").json() == {"status": "blocked"}
    assert show(moved) == 200  # a wrong choice is no dead end
    assert client.post("/api/doctor/links/recover").json() == {"status": "repaired"}
    assert not _pending_tracks(client)
    deps.conn.close()


@pytest.mark.parametrize("change", ["recording", "staged", "missing_identity"])
def test_an_event_rejects_replaced_audio_even_at_the_same_path(tmp_path, monkeypatch, change):
    deps, collection, client, audio = _three_ready(tmp_path, monkeypatch)
    plan = _review(client)
    if change == "recording":
        with closing(sqlite3.connect(collection)) as db, db:
            db.execute("UPDATE djmdContent SET Title = 'Another track' WHERE ID = 'mirage-long'")
    elif change == "staged":
        staged = audio / "Lumen - Ondes.wav"
        other = audio / "replacement.wav"
        demo.silent_file(other)
        other.replace(staged)
    else:
        plan["tracks"][0].pop("review_identity")
    refused = _send(client, plan)
    assert (refused.status_code, refused.json().get("error")) == (409, "stale_snapshot")
    assert _tagged(collection) == [] and not list(deps.backups_root.glob("*"))
    assert _send(client, _review(client)).json()["applied"] == 3
    deps.conn.close()


def test_a_track_ready_since_the_review_waits_for_the_next_send(tmp_path, monkeypatch):
    deps, collection, client, _ = _three_ready(tmp_path, monkeypatch)
    plan = _review(client)
    late = plan["tracks"].pop()
    assert _send(client, plan).json()["applied"] == 2
    event = client.get(ROOT).json()
    assert event["status"] == "partially_applied"
    assert [t["id"] for t in event["tracks"] if t["status"] != "applied"] == [late["id"]]
    assert len(_tagged(collection)) == 2
    assert _send(client, {**plan, "tracks": [{**late, "content_id": "other"}]}).status_code == 409
    assert _send(client, {**plan, "tracks": [late]}).json()["applied"] == 1
    deps.conn.close()


def test_a_playlist_that_is_gone_comes_back_with_the_next_send(tmp_path, monkeypatch):
    deps, collection, client, _ = _cut_send(tmp_path, monkeypatch)

    def playlists():
        with closing(sqlite3.connect(collection)) as db:
            return db.execute("SELECT Name FROM djmdPlaylist WHERE Attribute = 4").fetchall()

    (name,) = playlists()
    with closing(sqlite3.connect(collection)) as db, db:
        db.execute("DELETE FROM djmdPlaylist WHERE Attribute = 4")
    assert client.post("/api/doctor/links/recover").json() == {"status": "blocked"}
    seen = client.get("/api/doctor/links/review").json()
    assert {row["state"] for row in seen["rows"]} == {"unlisted"}
    assert _accept(client, seen, True).status_code == 400
    assert _accept(client, seen, False).json() == {"status": "accepted"}
    assert _send(client, _review(client)).json()["applied"] == 3
    assert playlists() == [name]
    assert len(_tagged(collection)) == 3  # and nothing twice
    deps.conn.close()


def test_a_library_send_that_was_cut_is_not_said_to_be_refused(tmp_path, monkeypatch):
    deps, _, client, _ = _three_ready(tmp_path, monkeypatch)
    source = repos.add_source(deps.conn, "s" * 22, tags=[])
    repos.replace_source_tracks(deps.conn, source["id"], [
        {"spotify_track_id": "t", "title": "Mirage", "status": "matched", "content_id": "mirage-long", "tags": []}])
    _cut(monkeypatch, library_service, lambda: client.post(
        "/api/library/apply", json={"review": client.get("/api/library/tracks").json()}))
    assert client.post("/api/doctor/links/recover").json() == {"status": "repaired"}
    deps.conn.close()


def test_an_outcome_is_logged_without_a_name_and_forgotten_after_the_next_send(tmp_path, monkeypatch, caplog):
    deps, _, client, audio = _cut_send(tmp_path, monkeypatch)
    caplog.clear()
    with caplog.at_level("INFO"):
        assert client.post("/api/doctor/links/recover").json() == {"status": "repaired"}
    (line,) = [r.getMessage() for r in caplog.records if "settled" in r.getMessage()]
    assert "state=repaired kind=event event_id=1 at=2" in line and line.endswith("tracks=3")
    assert not any(word in caplog.text for word in ("Maud", "Mirage", "Riviera"))
    assert client.get("/api/status").json()["link_recovery"]["state"] == "repaired"

    client.post(f"{ROOT}/tracks", json={"title": "Contre-jour", "artist": "Lumen"})
    demo.silent_file(audio / "Lumen - Contre-jour.wav")
    client.post(f"{ROOT}/claim")
    assert _send(client, _review(client)).json()["applied"] == 1
    assert "link_recovery" not in client.get("/api/status").json()
    deps.conn.close()


@pytest.mark.parametrize("damage", ['"version": 2', '"version": 1, "x": 1'], ids=["version", "checksum"])
def test_an_unreadable_journal_logs_where_it_failed_once(tmp_path, monkeypatch, caplog, damage):
    deps, _, client, _ = _cut_send(tmp_path, monkeypatch)
    deps.conn.execute("UPDATE pending_links SET payload = replace(payload, '\"version\": 1', ?)", (damage,))
    caplog.clear()
    assert client.post("/api/doctor/links/recover").json() == {"status": "blocked"}
    for _ in range(3):
        assert client.get("/api/status").json()["link_recovery"]["reason"] == "unreadable"
    (line,) = [r.getMessage() for r in caplog.records if r.name == "syncbox.link_recovery"]
    assert re.fullmatch(r"Link recovery deferred \(unreadable, Blocked link_recovery\.py:\d+\)", line)
    refused = client.get("/api/doctor/links/review")
    assert (refused.status_code, refused.json()["message"]) == (409, "link_journal_unreadable")
    deps.conn.close()


def test_the_user_settles_track_by_track_what_nobody_can_prove(tmp_path, monkeypatch):
    deps, collection, client, _ = _cut_send(tmp_path, monkeypatch)
    with closing(sqlite3.connect(collection)) as db, db:  # then, by hand in Rekordbox
        db.execute("DELETE FROM djmdSongMyTag WHERE ContentID = 'mirage-long'")
    assert client.post("/api/doctor/links/recover").json() == {"status": "blocked"}
    assert client.get("/api/status").json()["link_recovery"]["reason"] == "collection_changed"

    seen = client.get("/api/doctor/links/review").json()
    ids = {row["title"]: row["id"] for row in seen["rows"]}
    assert {row["title"]: row["state"] for row in seen["rows"]} == {
        "Mirage": "untagged", "Riviera": "applied", "Ondes": "applied"}
    before = collection.read_bytes()

    def answer(**titles):
        return client.post("/api/doctor/links/accept", json={
            "token": seen["token"], "choices": {ids[title]: ok for title, ok in titles.items()}})

    assert answer(Riviera=True, Ondes=True).status_code == 400  # one was not looked at
    assert answer(Mirage=True, Riviera=True, Ondes=True).status_code == 400  # it has no tag
    assert client.get("/api/status").json()["link_recovery_pending"] is True
    assert answer(Mirage=False, Riviera=True, Ondes=False).json() == {"status": "accepted"}
    assert collection.read_bytes() == before
    status = client.get("/api/status").json()
    assert "link_recovery_pending" not in status
    told = status["link_recovery"]
    assert (told["state"], told["kept"], told["left"], told["name"]) == ("accepted", 1, 2, "Maud & Léo")
    counts = client.get("/api/events").json()["events"][0]
    assert counts["counts"] == {"applied": 41, "matched": 1, "ready": 1}
    assert counts["status"] == "partially_applied"
    assert client.get("/api/doctor/links/review").status_code == 409

    # what was left goes again, and Ondes is not imported twice
    assert _send(client, _review(client)).json()["applied"] == 2
    assert [title for _, _, title in _tagged(collection)] == ["Mirage (Extended Mix)", "Ondes", "Riviera"]
    deps.conn.close()


def test_the_reference_case_on_a_real_write(tmp_path, monkeypatch):
    deps, collection, client, audio = _three_ready(tmp_path, monkeypatch)
    first = _review(client)
    assert len(first["tracks"]) == 3
    untouched = client.get("/api/events/2").json()
    (audio / "Lumen - Ondes.wav").unlink()  # between the review and the click
    refused = _send(client, first)
    assert (refused.status_code, refused.json()["error"]) == (409, "stale_snapshot")
    assert _tagged(collection) == []
    assert not list(deps.backups_root.glob("*"))

    second = _review(client)
    assert len(second["tracks"]) == 2
    assert _send(client, second).json()["applied"] == 2
    assert _tagged(collection) == [
        ("Situation", "Maud & Léo", "Mirage (Extended Mix)"), ("Situation", "Maud & Léo", "Riviera")]
    assert client.get("/api/events").json()["events"][0]["counts"] == {"applied": 42, "missing": 1}
    assert client.get("/api/events/2").json() == untouched

    assert _send(client, second).status_code == 409  # the same click again
    assert len(_tagged(collection)) == 2
    assert len(list(deps.backups_root.glob("*"))) == 1
    deps.conn.close()
