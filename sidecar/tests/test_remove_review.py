"""Taking tracks out and deleting an event, on the demo nights and a disposable
collection: what each one does, what it leaves alone, and what a cut leaves."""

import json
import sqlite3
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import pytest
from demo import server as demo
from test_send_review import ROOT, _accept, _cut, _review, _send, _three_ready

from syncbox import event_delete, event_remove, events_service, platform_os

OTHER = "/api/events/2"


@pytest.fixture
def sent(tmp_path, monkeypatch):
    """Mirage (already owned), Riviera and Ondes (brought by the event), all sent."""
    trash = []

    def delete_file(path, *, consent_to_permanent_delete=False):
        trash.append(Path(path).name)
        Path(path).unlink()
        return "trashed"

    for module in (event_delete, event_remove, events_service):
        monkeypatch.setattr(module, "delete_file", delete_file, raising=False)
    deps, collection, client, audio = _three_ready(tmp_path, monkeypatch)
    assert _send(client, _review(client)).json()["applied"] == 3
    yield deps, collection, client, audio, trash
    deps.conn.close()


def _ids(client, *titles, root=ROOT):
    return [t["id"] for title in titles for t in client.get(root).json()["tracks"] if t["title"] == title]


def _entry(collection, title):
    with closing(sqlite3.connect(collection)) as db:
        return db.execute(
            "SELECT ID, FolderPath, rb_local_deleted FROM djmdContent WHERE Title = ?", (title,)
        ).fetchone()


def _elsewhere(client, title, content_id):
    """The same recording, chosen in another event and not sent yet."""
    track = client.post(f"{OTHER}/tracks", json={"title": title, "artist": "Lumen"}).json()
    client.post(f"{OTHER}/tracks/{track['id']}/match", json={"content_id": content_id}).raise_for_status()
    return track


def _plan_removal(client, ids):
    return client.post(f"{ROOT}/tracks/remove", json={"track_ids": ids}).json()


def _remove(client, ids, plan):
    return client.post(f"{ROOT}/tracks/remove", json={"track_ids": ids, "dry_run": False, "plan": plan})


def _delete(client, plan):
    return client.post(f"{ROOT}/delete", json={"dry_run": False, "plan": plan})


def test_what_another_event_is_about_to_send_is_not_taken_out(sent):
    _, collection, client, audio, trash = sent
    content_id, _, _ = _entry(collection, "Riviera")
    _elsewhere(client, "Riviera", content_id)
    ids = _ids(client, "Riviera")
    plan = _plan_removal(client, ids)
    assert [(u["kind"], u["used_by"]) for u in plan["unresolved"]] == [("used_elsewhere", ["Club Atlas"])]
    assert _remove(client, ids, plan).status_code == 400
    assert (audio / "Lumen - Riviera.wav").exists() and trash == []


def test_deleting_the_event_moves_what_another_one_is_about_to_send(sent):
    _, collection, client, audio, trash = sent
    content_id, _, _ = _entry(collection, "Riviera")
    _elsewhere(client, "Riviera", content_id)
    plan = client.post(f"{ROOT}/delete", json={}).json()
    done = _delete(client, plan)
    assert done.status_code == 200, done.text
    _, path, deleted = _entry(collection, "Riviera")
    # the Collection has it before its first place is emptied
    assert not deleted and "Collection" in path and Path(path).is_file()
    assert sorted(trash) == ["Lumen - Ondes.wav", "Lumen - Riviera.wav"]
    (there,) = [t for t in client.get(OTHER).json()["tracks"] if t["content_id"] == content_id]
    assert there["status"] == "matched"


def _backups(tmp_path):
    return sorted(p.name for p in (tmp_path / "backups").glob("rekordbox-db-*"))


def test_taking_tracks_out_is_not_deleting_the_event(sent):
    """The expected outcome of the lot: two different effects, the marks kept."""
    _, collection, client, audio, trash = sent
    with closing(sqlite3.connect(collection)) as db, db:
        db.execute("INSERT INTO djmdCue (ID, ContentID, rb_local_deleted) VALUES ('cue-1', 'mirage-long', 0)")
    ids = _ids(client, "Mirage", "Riviera")
    plan = _plan_removal(client, ids)
    assert {t["title"]: (t["action"], t["file_deleted"]) for t in plan["tracks"]} == {
        "Mirage": ("keep_in_place", False), "Riviera": ("delete_with_event", True)}
    assert _remove(client, ids, plan).status_code == 200
    assert trash == ["Lumen - Riviera.wav"]
    # the event, its tag and its playlist are still there, with what stays
    assert _active_tags(collection) == [_entry(collection, "Ondes")[:1]]
    with closing(sqlite3.connect(collection)) as db:
        playlist = "SELECT rb_local_deleted FROM djmdPlaylist WHERE Attribute = 4"
        assert db.execute(playlist).fetchall() == [(0,)]
        assert _entry(collection, "Riviera")[2] == 1

    # the whole event: its tag and its playlist go, the owned track still does not
    assert _delete(client, client.post(f"{ROOT}/delete", json={}).json()).status_code == 200
    with closing(sqlite3.connect(collection)) as db:
        assert db.execute(playlist).fetchall() == [(1,)]
        assert db.execute("SELECT rb_local_deleted FROM djmdContent WHERE ID = 'mirage-long'").fetchall() == [(0,)]
        assert db.execute("SELECT ID FROM djmdCue WHERE rb_local_deleted = 0").fetchall() == [("cue-1",)]
    assert trash == ["Lumen - Riviera.wav", "Lumen - Ondes.wav"] and not audio.exists()
    assert client.get(ROOT).status_code == 404


def _active_tags(collection):
    with closing(sqlite3.connect(collection)) as db:
        return db.execute("SELECT ContentID FROM djmdSongMyTag WHERE rb_local_deleted = 0").fetchall()


def test_a_removal_cut_after_its_write_is_settled_without_writing_again(sent, tmp_path, monkeypatch):
    _, collection, client, audio, trash = sent
    ids = _ids(client, "Mirage", "Riviera")
    plan = _plan_removal(client, ids)
    _cut(monkeypatch, event_remove, lambda: _remove(client, ids, plan))
    told = client.get("/api/status").json()["link_recovery"]
    assert (told["kind"], told["name"], told["tracks"]) == ("removal", "Maud & Léo", 2)
    assert trash == []
    written, backups = collection.read_bytes(), _backups(tmp_path)

    assert client.post("/api/doctor/links/recover").json() == {"status": "repaired"}
    rows = {t["title"]: t for t in client.get(ROOT).json()["tracks"]}
    assert [rows[t]["status"] for t in ("Mirage", "Riviera", "Ondes")] == ["removed", "removed", "applied"]
    # what is left is a file, named, and trashed only when the user says so
    left = client.get(f"{ROOT}/unlisted").json()["unlisted"]
    assert [Path(one["path"]).name for one in left] == ["Lumen - Riviera.wav"]
    ondes = audio / "Lumen - Ondes.wav"
    kept = {"path": str(ondes), "mark": events_service.file_mark(ondes)}
    assert client.post(f"{ROOT}/unlisted/trash", json={"files": [*left, kept]}).status_code == 409
    assert trash == []
    assert client.post(f"{ROOT}/unlisted/trash", json={"files": left}).json() == {
        "removed_files": [left[0]["path"]], "permanently": False}
    assert trash == ["Lumen - Riviera.wav"]
    assert (collection.read_bytes(), _backups(tmp_path)) == (written, backups)


def test_a_removal_cut_before_its_write_changes_nothing(sent, monkeypatch):
    _, collection, client, audio, trash = sent
    ids = _ids(client, "Riviera")
    plan = _plan_removal(client, ids)

    def refuse(*_):
        raise RuntimeError("cut before the commit")

    with monkeypatch.context() as once:
        once.setattr(event_remove, "soft_delete_content", refuse)
        assert _remove(client, ids, plan).status_code == 500
    assert "link_recovery_pending" not in client.get("/api/status").json()
    assert trash == [] and len(_active_tags(collection)) == 3
    assert _remove(client, ids, _plan_removal(client, ids)).status_code == 200


def test_the_user_settles_a_removal_nobody_can_prove(sent, monkeypatch):
    _, collection, client, _, _ = sent
    ids = _ids(client, "Mirage", "Riviera")
    plan = _plan_removal(client, ids)
    _cut(monkeypatch, event_remove, lambda: _remove(client, ids, plan))
    with closing(sqlite3.connect(collection)) as db, db:  # then Mirage is tagged again by hand
        db.execute("UPDATE djmdSongMyTag SET rb_local_deleted = 0 WHERE ContentID = 'mirage-long'")
    assert client.post("/api/doctor/links/recover").json() == {"status": "blocked"}
    seen = client.get("/api/doctor/links/review").json()
    assert {row["title"]: row["state"] for row in seen["rows"]} == {"Mirage": "present", "Riviera": "applied"}
    assert _accept(client, seen, True).status_code == 400  # Mirage is still in it
    choices = {row["id"]: row["state"] == "applied" for row in seen["rows"]}
    assert client.post("/api/doctor/links/accept", json={
        "token": seen["token"], "choices": choices}).json() == {"status": "accepted"}
    rows = {t["title"]: t["status"] for t in client.get(ROOT).json()["tracks"]}
    assert (rows["Mirage"], rows["Riviera"]) == ("applied", "removed")
    assert client.get("/api/events").json()["events"][0]["status"] == "applied"


def test_a_deletion_cut_after_its_write_only_finishes_the_cleanup(sent, tmp_path, monkeypatch):
    _, collection, client, audio, trash = sent
    plan = client.post(f"{ROOT}/delete", json={}).json()

    def cut(*_, **__):
        raise RuntimeError("cut before the cleanup")

    with monkeypatch.context() as once:
        once.setattr(event_delete, "_cleanup_planned_files", cut)
        assert _delete(client, plan).status_code == 500
    listed = client.get("/api/events").json()["events"][0]
    assert listed["delete_phase"] == "committed" and "delete_plan" not in listed
    # nothing else can be done with it meanwhile
    ids = _ids(client, "Riviera")
    for refused in (client.post(f"{ROOT}/tracks/remove", json={"track_ids": ids}),
                    client.post(f"{ROOT}/reapply", json={"review": {}})):
        assert (refused.status_code, refused.json()["message"]) == (409, "event_deletion_unfinished")

    written, backups = collection.read_bytes(), _backups(tmp_path)
    again = client.post(f"{ROOT}/delete", json={}).json()
    assert again["resume"] == "cleanup"
    assert _delete(client, again).json()["cleanup_only"] is True
    assert (collection.read_bytes(), _backups(tmp_path)) == (written, backups)
    assert sorted(trash) == ["Lumen - Ondes.wav", "Lumen - Riviera.wav"]


def test_a_deletion_cut_before_its_write_is_planned_again_once_rekordbox_moved(sent, monkeypatch):
    """That plan could never run again: the event was stuck for good."""
    deps, collection, client, _, trash = sent
    plan = client.post(f"{ROOT}/delete", json={}).json()
    deps.conn.execute(
        "UPDATE events SET delete_plan = ?, delete_phase = 'destinations_ready' WHERE id = 1",
        (event_delete.json.dumps(plan),))
    before = collection.read_bytes()
    again = client.post(f"{ROOT}/delete", json={}).json()
    assert again["resume"] == "retry" and collection.read_bytes() == before
    # nothing was written: the event can be kept after all
    assert client.get(ROOT).json()["delete_phase"] is None
    with closing(sqlite3.connect(collection)) as db, db:
        db.execute("UPDATE djmdContent SET Title = 'Mirage (live)' WHERE ID = 'mirage-long'")
    fresh = client.post(f"{ROOT}/delete", json={}).json()
    assert "resume" not in fresh and "Mirage (live)" in [t["title"] for t in fresh["tracks"]]
    assert _delete(client, fresh).status_code == 200 and len(trash) == 2


def test_a_file_another_event_sent_from_this_folder_is_moved(sent):
    """Rekordbox plays it for the other event alone: this one's tag says nothing."""
    deps, collection, client, audio, trash = sent
    (track,) = _ids(client, "Riviera")
    content_id, path, _ = _entry(collection, "Riviera")
    with closing(sqlite3.connect(collection)) as db, db:
        db.execute("UPDATE djmdSongMyTag SET rb_local_deleted = 1 WHERE ContentID = ?", (content_id,))
    deps.conn.execute(
        "UPDATE event_tracks SET status = 'ready', content_id = NULL WHERE id = ?", (track,))
    # not sent by this event any more: its file stays, since Rekordbox plays it
    plan = _plan_removal(client, [track])
    assert [(t["action"], t["file_deleted"], t["shared_with_kept_track"]) for t in plan["tracks"]] == [
        ("never_applied", False, True)]

    plan = client.post(f"{ROOT}/delete", json={}).json()
    (moved,) = [t for t in plan["tracks"] if t["content_id"] == content_id]
    assert (moved["action"], moved["tagged"]) == ("migrate_to_collection", False)
    assert _delete(client, plan).status_code == 200
    _, now, deleted = _entry(collection, "Riviera")
    assert not deleted and now != path and Path(now).is_file()


def test_a_file_another_event_is_about_to_send_stops_the_deletion(sent):
    deps, _, client, audio, trash = sent
    wav = audio / "Lumen - Contre-jour.wav"
    wav.write_bytes((audio / "Lumen - Ondes.wav").read_bytes())
    there = client.post(f"{OTHER}/tracks", json={"title": "Contre-jour", "artist": "Lumen"}).json()
    deps.conn.execute(
        "UPDATE event_tracks SET status = 'ready', staging_file_path = ? WHERE id = ?", (str(wav), there["id"]))
    plan = client.post(f"{ROOT}/delete", json={}).json()
    assert [(u["kind"], u["title"], u["used_by"]) for u in plan["unresolved"]] == [
        ("used_elsewhere", wav.name, ["Club Atlas"])]
    assert _delete(client, plan).status_code == 400 and trash == [] and wav.exists()


def test_a_chosen_track_never_sent_leaves_without_asking_to_close_rekordbox(sent, monkeypatch):
    _, collection, client, _, trash = sent
    track = client.post(f"{ROOT}/tracks", json={"title": "Autre", "artist": "Lumen"}).json()
    client.post(f"{ROOT}/tracks/{track['id']}/match", json={"content_id": "mirage-radio"})
    before = collection.read_bytes()
    plan = _plan_removal(client, [track["id"]])
    assert [t["action"] for t in plan["tracks"]] == ["never_applied"] and plan["needs_rekordbox"] is False
    assert _remove(client, [track["id"]], plan).status_code == 200
    assert collection.read_bytes() == before and trash == []


def test_agreeing_to_a_permanent_deletion_half_way_finishes_it(sent, monkeypatch):
    _, _, client, audio, _ = sent
    for name in ("a.wav", "b.wav"):
        (audio / name).write_bytes((audio / "Lumen - Ondes.wav").read_bytes())
    client.post(f"{ROOT}/claim")
    for title in ("a.wav", "b.wav"):  # adopted, then taken out: their files stay
        (track,) = [t["id"] for t in client.get(ROOT).json()["tracks"] if (t["staging_file_path"] or "").endswith(f"/{title}")]
        monkeypatch.setattr(event_remove, "_cleanup_files", lambda *a, **k: ([], []))
        assert _remove(client, [track], _plan_removal(client, [track])).status_code == 200
    left = client.get(f"{ROOT}/unlisted").json()["unlisted"]
    assert len(left) == 2

    def no_trash(path, *, consent_to_permanent_delete=False):
        if path == left[1]["path"] and not consent_to_permanent_delete:
            raise platform_os.PermanentDeleteConsentRequired(Path(path), OSError())
        Path(path).unlink()
        return "deleted_permanently"

    monkeypatch.setattr(events_service, "delete_file", no_trash)
    asked = client.post(f"{ROOT}/unlisted/trash", json={"files": left})
    assert asked.status_code == 428
    done = client.post(f"{ROOT}/unlisted/trash", json={"files": left, "consent_to_permanent_delete": True})
    assert done.json() == {"removed_files": [left[1]["path"]], "permanently": True}
    assert not any(Path(one["path"]).exists() for one in left)


# --- a deletion that was cut, days later -------------------------------------


def _cut_cleanup(client, monkeypatch, at="_cleanup_planned_files"):
    """Rekordbox has it all, and no file has moved yet."""
    def cut(*_, **__):
        raise RuntimeError("cut before the cleanup")

    plan = client.post(f"{ROOT}/delete", json={}).json()
    with monkeypatch.context() as once:
        once.setattr(event_delete, at, cut)
        assert _delete(client, plan).status_code == 500
    return plan


def _cut_before_write(deps, client, phase="backup_ready"):
    plan = client.post(f"{ROOT}/delete", json={}).json()
    deps.conn.execute(
        "UPDATE events SET delete_plan = ?, delete_phase = ? WHERE id = 1", (json.dumps(plan), phase))
    return plan


def _pick_file(client, title, wav):
    """Another event takes the file where it is."""
    there = client.post(f"{OTHER}/tracks", json={"title": title, "artist": "Lumen"}).json()
    client.post(f"/api/missing/event/{there['id']}/status",
                json={"status": "relinked", "path": str(wav)}).raise_for_status()
    return there["id"]


def _names(files):
    return sorted(Path(one["path"] if isinstance(one, dict) else one).name for one in files)


def test_finishing_a_deletion_leaves_what_another_event_took_since(sent, monkeypatch):
    _, _, client, audio, trash = sent
    _cut_cleanup(client, monkeypatch)
    wav = audio / "Lumen - Riviera.wav"
    there = _pick_file(client, "Riviera", wav)
    again = client.post(f"{ROOT}/delete", json={}).json()
    assert [(Path(one["path"]).name, one["reason"], one["used_by"]) for one in again["left"]["keep"]] == [
        ("Lumen - Riviera.wav", "used", ["Club Atlas"])]
    assert _names(again["left"]["trash"]) == ["Lumen - Ondes.wav"]
    done = _delete(client, again)
    assert done.status_code == 200, done.text
    assert trash == ["Lumen - Ondes.wav"] and wav.exists()
    assert client.get(ROOT).status_code == 404
    (row,) = [t for t in client.get(OTHER).json()["tracks"] if t["id"] == there]
    assert (row["status"], row["staging_file_path"]) == ("ready", str(wav))


def test_a_file_taken_after_the_last_look_is_not_trashed(sent, monkeypatch):
    _, _, client, audio, trash = sent
    _cut_cleanup(client, monkeypatch)
    seen = client.post(f"{ROOT}/delete", json={}).json()
    assert seen["left"]["keep"] == []
    _pick_file(client, "Riviera", audio / "Lumen - Riviera.wav")
    assert _delete(client, seen).status_code == 400
    assert trash == [] and client.get(ROOT).json()["delete_phase"] == "committed"


def test_a_cut_deletion_is_planned_again_on_what_other_events_count_on(sent):
    deps, collection, client, _, trash = sent
    old = _cut_before_write(deps, client)
    content_id, _, _ = _entry(collection, "Riviera")
    _elsewhere(client, "Riviera", content_id)
    assert _delete(client, old).status_code == 409 and trash == []
    again = client.post(f"{ROOT}/delete", json={}).json()
    assert again["resume"] == "retry"
    assert {t["title"]: t["action"] for t in again["tracks"]}["Riviera"] == "migrate_to_collection"
    assert _delete(client, again).status_code == 200
    _, path, deleted = _entry(collection, "Riviera")
    assert not deleted and Path(path).is_file()


def _finder(audio, _):
    (audio / ".DS_Store").write_bytes(b"x")


def _added(audio, _):
    (audio / "new.wav").write_bytes(b"mine")


def _edited(audio, _):
    (audio / "Lumen - Ondes.wav").write_bytes(b"tagged since")


def _copy_edited(audio, collection):
    copy = Path(_entry(collection, "Riviera")[1])
    copy.write_bytes(copy.read_bytes() + b"tagged since")


def _kept_deleted(audio, collection):
    with closing(sqlite3.connect(collection)) as db, db:
        db.execute("UPDATE djmdContent SET rb_local_deleted = 1 WHERE ID = 'mirage-long'")


@pytest.mark.parametrize(("change", "kept"), [
    (_finder, []),
    (_added, [("new.wav", "added")]),
    (_edited, [("Lumen - Ondes.wav", "changed")]),
    (_copy_edited, [("Lumen - Riviera.wav", "copy_missing")]),
    (_kept_deleted, []),
])
def test_a_deletion_cut_after_its_write_can_always_be_finished(sent, monkeypatch, change, kept):
    """Each of these used to refuse for ever, without naming the file."""
    _, collection, client, audio, trash = sent
    _elsewhere(client, "Riviera", _entry(collection, "Riviera")[0])  # so Riviera is moved
    _cut_cleanup(client, monkeypatch)
    change(audio, collection)
    again = client.post(f"{ROOT}/delete", json={}).json()
    assert again["resume"] == "cleanup"
    assert [(Path(one["path"]).name, one["reason"]) for one in again["left"]["keep"]] == kept
    done = _delete(client, again)
    assert done.status_code == 200, done.text
    assert client.get(ROOT).status_code == 404
    names = {name for name, _ in kept}
    assert set(trash) == {"Lumen - Ondes.wav", "Lumen - Riviera.wav"} - names
    assert {path.name for path in audio.glob("*")} == names


def test_a_deletion_cut_before_its_write_survives_any_change_since(sent):
    """The collection, its playlist file and a file of the folder all moved on."""
    deps, collection, client, audio, trash = sent
    xml = collection.with_name(event_delete.XML_NAME)
    xml.write_text("<before/>")
    _cut_before_write(deps, client, "mutating")
    xml.write_text("<since/>")
    (audio / "Lumen - Ondes.wav").write_bytes(b"tagged since")
    with closing(sqlite3.connect(collection)) as db, db:
        db.execute("UPDATE djmdContent SET Title = 'Mirage (live)' WHERE ID = 'mirage-long'")
    again = client.post(f"{ROOT}/delete", json={}).json()
    assert again["resume"] == "retry"
    done = _delete(client, again)
    assert done.status_code == 200, done.text
    assert len(trash) == 2 and xml.read_text() == "<since/>"


def test_finishing_a_deletion_does_not_bring_an_old_playlist_file_back(sent, monkeypatch):
    _, collection, client, _, _ = sent
    xml = collection.with_name(event_delete.XML_NAME)
    xml.write_text("<before/>")
    _cut_cleanup(client, monkeypatch)
    assert xml.read_text() == "<before/>"
    xml.write_text("<since/>")
    assert _delete(client, client.post(f"{ROOT}/delete", json={}).json()).status_code == 200
    assert xml.read_text() == "<since/>"


def test_a_cut_before_syncbox_noted_the_write_is_seen_in_rekordbox(sent, monkeypatch):
    deps, collection, client, _, trash = sent
    _cut_cleanup(client, monkeypatch)
    # killed between the two, then a track that stays is moved by hand
    deps.conn.execute("UPDATE events SET delete_committed = 0, delete_phase = 'mutating' WHERE id = 1")
    with closing(sqlite3.connect(collection)) as db, db:
        db.execute("UPDATE djmdContent SET FolderPath = '/elsewhere/mirage.wav' WHERE ID = 'mirage-long'")
    written = collection.read_bytes()
    again = client.post(f"{ROOT}/delete", json={}).json()
    assert again["resume"] == "cleanup"
    assert client.get(ROOT).json()["delete_phase"] == "mutating"  # looking writes nothing
    assert _delete(client, again).json()["cleanup_only"] is True
    assert collection.read_bytes() == written and len(trash) == 2


def test_a_deletion_cut_by_the_previous_version_can_be_finished(sent, monkeypatch):
    deps, _, client, _, trash = sent
    plan = _cut_cleanup(client, monkeypatch)
    plan["plan_version"] = 1
    for track in plan["tracks"]:
        del track["used_by"], track["playlists"]
    del plan["needs_rekordbox"]
    deps.conn.execute("UPDATE events SET delete_plan = ? WHERE id = 1", (json.dumps(plan),))
    again = client.post(f"{ROOT}/delete", json={}).json()
    assert again["plan_version"] == 1
    assert _delete(client, again).status_code == 200 and len(trash) == 2


# --- a drive that is not there, and an event that is not whole ---------------


def test_an_unplugged_drive_stops_every_deletion(sent, tmp_path, monkeypatch):
    _, collection, client, audio, trash = sent
    ids = _ids(client, "Riviera")
    removal, deletion = _plan_removal(client, ids), client.post(f"{ROOT}/delete", json={}).json()
    (audio / "Lumen - Rien.wav").write_bytes(b"x")
    loose = [{"path": str(audio / "Lumen - Rien.wav"), "mark": "any"}]
    written = collection.read_bytes()
    away = (tmp_path / "music").rename(tmp_path / "away")
    for path, body in (
        ("delete", {}), ("delete", {"dry_run": False, "plan": deletion}),
        ("tracks/remove", {"track_ids": ids}),
        ("tracks/remove", {"track_ids": ids, "dry_run": False, "plan": removal}),
        ("unlisted/trash", {"files": loose}),
    ):
        refused = client.post(f"{ROOT}/{path}", json=body)
        assert (refused.status_code, refused.json()["message"]) == (409, "storage_unavailable"), path
    assert collection.read_bytes() == written and trash == []
    away.rename(tmp_path / "music")
    _cut_cleanup(client, monkeypatch)
    away = (tmp_path / "music").rename(tmp_path / "away")
    assert client.post(f"{ROOT}/delete", json={}).status_code == 409
    assert client.get(ROOT).status_code == 200  # still there to finish
    away.rename(tmp_path / "music")
    assert _delete(client, client.post(f"{ROOT}/delete", json={}).json()).status_code == 200
    assert set(trash) >= {"Lumen - Ondes.wav", "Lumen - Riviera.wav"}


def test_an_event_to_finish_accepts_nothing_else(sent, monkeypatch):
    deps, _, client, audio, _ = sent
    _cut_cleanup(client, monkeypatch)
    track = client.get(ROOT).json()["tracks"][0]["id"]
    for method, path, body in (
        ("PATCH", ROOT, {"pinned": True}), ("POST", f"{ROOT}/match", {}), ("POST", f"{ROOT}/claim", {}),
        ("POST", f"{ROOT}/refresh", {}), ("POST", f"{ROOT}/tracks", {"title": "x"}),
        ("POST", f"{ROOT}/unlisted/trash", {"files": [{"path": "x", "mark": "x"}]}),
        ("POST", f"{ROOT}/apply", {"review": {}}), ("DELETE", f"{ROOT}/tracks/{track}", None),
        ("POST", f"{ROOT}/tracks/{track}/match", {"content_id": None}),
        ("POST", f"/api/missing/event/{track}/status", {"status": "wont_fix"}),
    ):
        refused = client.request(method, path, json=body)
        assert (refused.status_code, refused.json()["message"]) == (409, "event_deletion_unfinished"), path
    assert client.get(ROOT).status_code == 200
    assert client.post(f"{OTHER}/match").status_code == 200


# --- who counts on a track ---------------------------------------------------


def _in_playlist(collection, title):
    with closing(sqlite3.connect(collection)) as db, db:
        db.execute("INSERT INTO djmdPlaylist (ID, Name, Attribute, ParentID, rb_local_deleted) "
                   "VALUES ('55', 'Mes favoris', 0, 'root', 0)")
        db.execute("INSERT INTO djmdSongPlaylist (ID, PlaylistID, ContentID, TrackNo, rb_local_deleted) "
                   "SELECT 's1', '55', ID, 1, 0 FROM djmdContent WHERE Title = ?", (title,))


def test_a_track_in_a_playlist_of_the_user_is_kept(sent):
    _, collection, client, _, trash = sent
    _in_playlist(collection, "Riviera")
    ids = _ids(client, "Riviera")
    plan = _plan_removal(client, ids)
    assert [(u["kind"], u["playlists"], u["resolution_options"]) for u in plan["unresolved"]] == [
        ("in_playlists", ["Mes favoris"], ["remove_from_playlists", "delete_event"])]
    assert _remove(client, ids, plan).status_code == 400

    plan = client.post(f"{ROOT}/delete", json={}).json()
    assert {t["title"]: (t["action"], t["playlists"]) for t in plan["tracks"]} == {
        "Mirage (Extended Mix)": ("keep_in_place", []), "Riviera": ("migrate_to_collection", ["Mes favoris"]),
        "Ondes": ("delete_with_event", [])}
    assert _delete(client, plan).status_code == 200
    _, path, deleted = _entry(collection, "Riviera")
    assert not deleted and Path(path).is_file()
    assert _entry(collection, "Ondes")[2] == 1


def test_an_entry_stays_when_only_its_file_is_used_elsewhere(sent):
    """Its cue points would go with it, and the other event would send a new one."""
    deps, collection, client, audio, trash = sent
    there = client.post(f"{OTHER}/tracks", json={"title": "Riviera", "artist": "Lumen"}).json()
    deps.conn.execute(
        "UPDATE event_tracks SET status = 'ready', content_id = NULL, staging_file_path = ? WHERE id = ?",
        (str(audio / "Lumen - Riviera.wav"), there["id"]))
    ids = _ids(client, "Riviera")
    plan = _plan_removal(client, ids)
    assert [(u["kind"], u["used_by"]) for u in plan["unresolved"]] == [("used_elsewhere", ["Club Atlas"])]
    assert _remove(client, ids, plan).status_code == 400
    assert not _entry(collection, "Riviera")[2] and trash == []


def _followed(deps, title, *, content_id=None, path=None, status="missing"):
    source = deps.conn.execute(
        "INSERT INTO sources (spotify_playlist_id, name) VALUES ('p1', 'Warm up') RETURNING id").fetchone()[0]
    deps.conn.execute(
        "INSERT INTO library_tracks (source_id, spotify_track_id, title, status, content_id, staging_file_path) "
        "VALUES (?, 's1', ?, ?, ?, ?)", (source, title, status, content_id, path and str(path)))


@pytest.mark.parametrize("by", ["entry", "file"])
def test_what_a_followed_playlist_counts_on_is_kept(sent, by):
    deps, collection, client, audio, trash = sent
    content_id, _, _ = _entry(collection, "Riviera")
    _followed(deps, "Riviera", **(
        {"content_id": content_id} if by == "entry" else {"path": audio / "Lumen - Riviera.wav"}))
    plan = _plan_removal(client, _ids(client, "Riviera"))
    assert [(u["kind"], u["used_by"]) for u in plan["unresolved"]] == [("used_elsewhere", ["Warm up"])]
    plan = client.post(f"{ROOT}/delete", json={}).json()
    assert _delete(client, plan).status_code == 200
    _, path, deleted = _entry(collection, "Riviera")
    assert not deleted and Path(path).is_file()
    if by == "file":  # and it is told where its file went
        assert deps.conn.execute("SELECT staging_file_path FROM library_tracks").fetchone()[0] == path


def test_two_tracks_playing_one_file_leave_with_it(sent):
    """Each entry used to keep the file for the other, both being deleted."""
    deps, collection, client, audio, trash = sent
    wav = str(audio / "Lumen - Riviera.wav")
    with closing(sqlite3.connect(collection)) as db, db:
        db.execute("UPDATE djmdContent SET FolderPath = ? WHERE Title = 'Ondes'", (wav,))
    deps.conn.execute("UPDATE event_tracks SET staging_file_path = ? WHERE title = 'Ondes' AND event_id = 1", (wav,))
    ids = _ids(client, "Riviera", "Ondes")
    alone = _plan_removal(client, ids[:1])
    assert alone["expected_file_deletions"] == []
    plan = _plan_removal(client, ids)
    assert plan["unresolved"] == []
    assert [t["file_deleted"] for t in plan["tracks"]] == [True, True]
    assert _remove(client, ids, plan).status_code == 200
    assert trash == ["Lumen - Riviera.wav"]


# --- the files outside the list ----------------------------------------------


def _loose(client, audio):
    (audio / "loose.wav").write_bytes((audio / "Lumen - Ondes.wav").read_bytes() + b"\0\0")
    return client.get(f"{ROOT}/unlisted").json()["unlisted"]


def test_a_file_replaced_since_it_was_shown_is_not_trashed(sent):
    _, _, client, audio, trash = sent
    seen = _loose(client, audio)
    assert _names(seen) == ["loose.wav"]
    (audio / "loose.wav").write_bytes((audio / "Lumen - Riviera.wav").read_bytes() + b"other")
    assert client.post(f"{ROOT}/unlisted/trash", json={"files": seen}).status_code == 409
    assert trash == []
    assert client.post(f"{ROOT}/unlisted/trash", json={"files": ["/x.wav"]}).status_code == 400


@pytest.mark.parametrize("how", ["link", "elsewhere"])
def test_a_folder_that_is_not_ours_is_never_cleaned(sent, tmp_path, how):
    deps, _, client, audio, trash = sent
    seen = _loose(client, audio)
    mine = tmp_path / "My Music"
    staging = audio.parent
    if how == "link":
        staging.rename(mine)
        staging.symlink_to(mine)
    else:
        (mine / "audio").mkdir(parents=True)
        (mine / "audio" / "private.wav").write_bytes((audio / "loose.wav").read_bytes())
        deps.conn.execute("UPDATE events SET staging_dir = ? WHERE id = 1", (str(mine),))
    assert client.get(f"{ROOT}/unlisted").json() == {"unlisted": []}
    assert client.post(f"{ROOT}/unlisted/trash", json={"files": seen}).status_code == 409
    assert client.post(f"{ROOT}/delete", json={}).status_code == 400 and trash == []


def test_a_track_set_aside_elsewhere_counts_on_nothing(sent):
    """The same answer for the files outside the list and for the deletion."""
    _, _, client, audio, _ = sent
    _loose(client, audio)
    there = _pick_file(client, "Contre-jour", audio / "loose.wav")
    assert client.get(f"{ROOT}/unlisted").json() == {"unlisted": []}
    assert client.post(f"{ROOT}/delete", json={}).json()["unresolved"]
    client.delete(f"{OTHER}/tracks/{there}").raise_for_status()
    assert _names(client.get(f"{ROOT}/unlisted").json()["unlisted"]) == ["loose.wav"]
    assert client.post(f"{ROOT}/delete", json={}).json()["unresolved"] == []


def test_a_removal_that_rekordbox_only_half_took_is_refused(sent, monkeypatch):
    _, collection, client, _, trash = sent
    ids = _ids(client, "Riviera")
    plan = _plan_removal(client, ids)
    with monkeypatch.context() as once:
        once.setattr(event_remove, "soft_delete_content", lambda *_: None)
        assert _remove(client, ids, plan).status_code >= 400
    with monkeypatch.context() as once:
        once.setattr(event_remove, "untag_content", lambda *_: None)
        assert _remove(client, ids, plan).status_code >= 400
    assert not _entry(collection, "Riviera")[2] and len(_active_tags(collection)) == 3 and trash == []


def test_an_event_never_sent_says_that_rekordbox_is_not_concerned(sent):
    _, collection, client, _, _ = sent
    plan = client.post(f"{OTHER}/delete", json={}).json()
    assert plan["needs_rekordbox"] is False
    before = collection.read_bytes()
    assert client.post(f"{OTHER}/delete", json={"dry_run": False, "plan": plan}).status_code == 200
    assert collection.read_bytes() == before


def test_a_file_rekordbox_plays_again_is_not_trashed(sent, monkeypatch):
    """Dropped back into Rekordbox by the user since the cut."""
    _, collection, client, audio, trash = sent
    _cut_cleanup(client, monkeypatch)
    wav = audio / "Lumen - Ondes.wav"
    with closing(sqlite3.connect(collection)) as db, db:
        db.execute("UPDATE djmdContent SET FolderPath = ? WHERE ID = 'mirage-long'", (str(wav),))
    again = client.post(f"{ROOT}/delete", json={}).json()
    assert again["left"]["keep"] == [{"path": str(wav), "reason": "used", "used_by": []}]
    assert _delete(client, again).status_code == 200
    assert trash == ["Lumen - Riviera.wav"] and wav.exists()


def test_who_uses_a_file_whose_copy_is_lost_keeps_the_one_that_is_left(sent, monkeypatch):
    deps, collection, client, audio, _ = sent
    wav = audio / "Lumen - Riviera.wav"
    _followed(deps, "Riviera", path=wav)
    _cut_cleanup(client, monkeypatch, at="_finish_deletion")
    Path(_entry(collection, "Riviera")[1]).unlink()
    again = client.post(f"{ROOT}/delete", json={}).json()
    assert [one["reason"] for one in again["left"]["keep"]] == ["copy_missing"]
    assert _delete(client, again).status_code == 200
    assert deps.conn.execute("SELECT staging_file_path FROM library_tracks").fetchone()[0] == str(wav)


def test_the_finder_file_is_nobodys(sent):
    _, _, client, audio, trash = sent
    (audio / ".DS_Store").write_bytes(b"x")
    plan = client.post(f"{ROOT}/delete", json={}).json()
    assert _names(plan["expected_file_deletions"]) == ["Lumen - Ondes.wav", "Lumen - Riviera.wav"]
    assert _delete(client, plan).status_code == 200
    assert ".DS_Store" not in trash and not audio.parent.exists()


def test_a_file_called_the_same_elsewhere_is_no_business_of_the_event(sent, tmp_path):
    """"01 Intro.mp3" exists in a hundred albums."""
    _, collection, client, audio, trash = sent
    album = tmp_path / "album" / "Lumen - Riviera.wav"
    album.parent.mkdir()
    album.write_bytes((audio / "Lumen - Riviera.wav").read_bytes())
    with closing(sqlite3.connect(collection)) as db, db:
        db.execute("INSERT INTO djmdContent (ID, Title, FolderPath, rb_local_deleted)"
                   " VALUES ('album', 'Another Riviera', ?, 0)", (str(album),))
    plan = client.post(f"{ROOT}/delete", json={}).json()
    assert "album" not in {track["content_id"] for track in plan["tracks"]}
    assert _delete(client, plan).status_code == 200
    assert _entry(collection, "Another Riviera")[1:] == (str(album), 0)
    assert album.is_file() and sorted(trash) == ["Lumen - Ondes.wav", "Lumen - Riviera.wav"]


def test_what_macos_writes_beside_a_file_goes_with_the_event(sent):
    _, _, client, audio, trash = sent
    (audio / "._Lumen - Riviera.wav").write_bytes(b"macOS")
    assert client.get(f"{ROOT}/unlisted").json()["unlisted"] == []
    plan = client.post(f"{ROOT}/delete", json={}).json()
    assert not any("._" in path for path in plan["expected_file_deletions"])
    assert _delete(client, plan).status_code == 200
    assert not audio.exists() and sorted(trash) == ["Lumen - Ondes.wav", "Lumen - Riviera.wav"]


def test_an_applied_track_that_left_the_playlist_is_still_in_rekordbox(sent):
    """Its row says that it left, not that it was taken out: only the reviewed
    removal may let go of it."""
    deps, _, client, _, _ = sent
    (track,) = _ids(client, "Riviera")
    deps.conn.execute(
        "UPDATE event_tracks SET prior_status = status, status = 'removed_upstream' WHERE id = ?", (track,))
    assert client.delete(f"{ROOT}/tracks/{track}").status_code == 409
    assert _ids(client, "Riviera") == [track]


def _twice(collection):
    """Rekordbox can hold the same tag twice on a track, one of them deleted or not."""
    with closing(sqlite3.connect(collection)) as db, db:
        db.execute("CREATE TEMP TABLE twin AS SELECT * FROM djmdSongMyTag WHERE rb_local_deleted = 0")
        db.execute("UPDATE twin SET ID = 'twin-' || ID, UUID = 'twin-' || UUID")
        db.execute("INSERT INTO djmdSongMyTag SELECT * FROM twin")


def test_a_tag_held_twice_is_one_tag(sent):
    deps, collection, client, _, trash = sent
    _twice(collection)
    deps.cache().invalidate()
    ids = _ids(client, "Riviera")
    plan = _plan_removal(client, ids)
    done = _remove(client, ids, plan)
    assert done.status_code == 200, done.text
    plan = client.post(f"{ROOT}/delete", json={}).json()
    assert len(plan["tracks"]) == len({track["content_id"] for track in plan["tracks"]}) == 2
    done = _delete(client, plan)
    assert done.status_code == 200, done.text
    assert _active_tags(collection) == [] and sorted(trash) == ["Lumen - Ondes.wav", "Lumen - Riviera.wav"]


def test_the_playlist_stays_where_the_user_moved_it_and_goes_with_the_event(sent):
    deps, collection, client, audio, _ = sent
    with closing(sqlite3.connect(collection)) as db, db:
        db.execute("UPDATE djmdPlaylist SET ParentID = 'mine' WHERE Attribute = 4")
    deps.cache().invalidate()
    client.post(f"{ROOT}/tracks", json={"title": "Encore", "artist": "Lumen"})
    demo.silent_file(audio / "Lumen - Encore.wav")
    client.post(f"{ROOT}/claim")
    assert _send(client, _review(client)).json()["applied"] == 1
    playlists = "SELECT ParentID, rb_local_deleted FROM djmdPlaylist WHERE Attribute = 4"
    with closing(sqlite3.connect(collection)) as db:
        assert db.execute(playlists).fetchall() == [("mine", 0)]
    assert _delete(client, client.post(f"{ROOT}/delete", json={}).json()).status_code == 200
    with closing(sqlite3.connect(collection)) as db:
        assert db.execute(playlists).fetchall() == [("mine", 1)]
