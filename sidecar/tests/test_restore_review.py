"""Going back to a backup, or taking the data of another computer: what it would
change is read in full first, and reading changes nothing. On the demo's
disposable collection."""

import hashlib
import json
import shutil
import sqlite3
from contextlib import closing

import pytest
from demo import server as demo
from pyrekordbox.masterdb.registry import RekordboxAgentRegistry
from starlette.testclient import TestClient
from test_api import inspected_import

from syncbox import api, appdb, rb
from syncbox.safety import backup, process_guard

GOOD, DAMAGED, OLD = (
    f"rekordbox-db-{stamp}" for stamp in ("20261220-184200", "20261212-201500", "20260701-090000"))


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(process_guard, "is_rekordbox_running", lambda: False)
    monkeypatch.setattr(process_guard, "assert_mutation_ready", lambda db_path: None)
    monkeypatch.setattr(RekordboxAgentRegistry, "__enabled__", True)  # restored afterwards
    deps = demo.deps_in(tmp_path, writable=True)
    collection = tmp_path / "collection.db"
    demo.play_checks(deps, collection)
    demo.play_backups(deps, collection)
    demo.use_collection(collection, patch=monkeypatch.setattr)
    yield deps, collection, TestClient(api.build_app(deps), base_url="http://127.0.0.1")
    deps.conn.close()


def _files(folder):
    return {str(one.relative_to(folder)): one.read_bytes() for one in folder.rglob("*") if one.is_file()}


def _check(client, name):
    return client.get(f"/api/doctor/backups/{name}/check")


def _states(client):
    listed = client.get("/api/doctor/backups").json()["backups"]
    return {one["name"]: one["verification"] for one in listed}


def test_a_check_says_what_the_restore_changes_and_touches_nothing(env):
    deps, collection, client = env
    deps.conn.execute("INSERT INTO events (name, slug, default_tag, spotify_playlist_id, staging_dir)"
                      " VALUES ('Later', 'later', 'Later', 'manual:later', '/x')")
    assert _states(client) == {GOOD: "unchecked", DAMAGED: "unchecked", OLD: "unavailable"}
    before = _files(deps.backups_root), collection.read_bytes()

    found = _check(client, GOOD).json()
    assert found["verification"] == "verified" and found["live"] is False
    assert found["now"]["tracks"] - found["then"]["tracks"] == 3
    assert found["now"]["playlists"] == found["then"]["playlists"]
    assert found["now"]["events"] - found["then"]["events"] == 1
    assert (_files(deps.backups_root), collection.read_bytes()) == before

    # what was announced is what happens, and the engine can tell afterwards
    assert client.post(f"/api/doctor/backups/{GOOD}/restore").status_code == 200
    after = _check(client, GOOD).json()
    assert after["live"] is True and after["now"] == found["then"] == after["then"]


def test_a_past_check_does_not_hide_a_new_damage(env):
    deps, _, client = env
    assert _check(client, GOOD).json()["verified"] and _states(client)[GOOD] == "verified"
    (deps.backups_root / GOOD / "collection.db").write_bytes(b"")
    assert _states(client)[GOOD] == "invalid"


@pytest.mark.parametrize("name, listed", [(DAMAGED, "invalid"), (OLD, "unavailable")])
def test_a_backup_without_proof_is_not_verified(env, name, listed):
    deps, collection, client = env
    live = collection.read_bytes()
    found = _check(client, name).json()
    assert found == {"verification": "invalid", "verified": False}
    assert _states(client)[name] == listed
    assert client.post(f"/api/doctor/backups/{name}/restore").status_code == 400
    assert collection.read_bytes() == live


def test_a_backup_of_a_later_syncbox_is_not_called_damaged(env):
    deps, _, client = env
    folder = deps.backups_root / GOOD
    copy = folder / "syncbox" / "syncbox.db"
    with closing(sqlite3.connect(copy)) as db:
        db.execute("PRAGMA user_version = 999")
    manifest = json.loads((folder / "manifest.json").read_text())
    manifest["files"]["syncbox/syncbox.db"] = {
        "size": copy.stat().st_size, "sha256": backup._sha256(copy)}
    (folder / "manifest.json").write_text(json.dumps(manifest))
    assert _check(client, GOOD).json()["verification"] == "newer"


def test_a_drive_that_leaves_does_not_condemn_its_backups(env, monkeypatch):
    deps, _, client = env
    away = deps.backups_root.with_name("away")
    real = backup._validate_manifest

    def unplugged(folder, **kwargs):
        deps.backups_root.rename(away)
        return real(folder, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(backup, "_validate_manifest", unplugged)
        assert _check(client, GOOD).status_code == 404
    away.rename(deps.backups_root)
    assert _states(client)[GOOD] == "unchecked"
    # and without the music folder, neither is even tried
    storage = deps.backups_root.parents[1]
    storage.rename(storage.with_name("gone"))
    # nor is there "no backup"
    listing = client.get("/api/doctor/backups")
    for answer in (listing, _check(client, GOOD), client.post(f"/api/doctor/backups/{GOOD}/restore")):
        assert (answer.status_code, answer.json()["message"]) == (409, "storage_unavailable")
    assert not storage.exists()


def test_an_import_is_counted_first_and_refused_in_words(env, tmp_path):
    deps, _, client = env
    exported = tmp_path / "data.db"
    assert client.post("/api/data/export", json={"path": str(exported)}).status_code == 200
    deps.conn.execute("DELETE FROM events WHERE name = ?", (demo.ATLAS,))
    kept = exported.read_bytes()

    found = client.post("/api/data/inspect", json={"path": str(exported)}).json()
    assert found["sha256"] == hashlib.sha256(kept).hexdigest()
    assert found["then"]["events"] - found["now"]["events"] == 1
    assert exported.read_bytes() == kept
    assert not list(tmp_path.glob("data.db-*"))

    newer, other = tmp_path / "newer.db", tmp_path / "other.db"
    newer.write_bytes(kept)
    with closing(sqlite3.connect(newer)) as db:
        db.execute("PRAGMA user_version = 999")
    other.write_text("{}")
    live = appdb.count_rows(deps.conn)
    for path, code in ((newer, "data_file_newer"), (other, "data_file_unreadable")):
        for route in ("inspect", "import"):
            answer = client.post(f"/api/data/{route}", json={"path": str(path)})
            assert (answer.status_code, answer.json()["message"]) == (400, code)
    answer = client.post("/api/settings/import", json={"path": str(exported)})
    assert answer.json()["message"] == "settings_file_unreadable"
    assert appdb.count_rows(deps.conn) == live


def test_import_requires_the_exact_export_even_when_counts_match(env, tmp_path):
    deps, _, client = env
    original = deps.conn
    deps.settings.update({"language": "fr"})
    source = appdb.export_data(original, tmp_path / "export.db")
    body = {"path": str(source)}
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    checked = client.post("/api/data/inspect", json=body).json()
    deps.settings.update({"language": "en"})
    replacement = appdb.export_data(original, tmp_path / "replacement.db")
    assert appdb.count_file(replacement) == checked["then"]
    replacement.replace(source)
    deps.settings.update({"language": "fr"})
    for request in ({**body, "sha256": digest}, body):
        refused = client.post("/api/data/import", json=request)
        assert (refused.status_code, refused.json().get("error")) == (409, "stale_snapshot")
        assert deps.conn is original and deps.settings.get("language") == "fr"
        assert deps.db_generation == 0
        assert not list(deps.app_db_path.parent.glob("*.pre-import-*"))
    again = client.post("/api/data/inspect", json=body).json()
    assert again["sha256"] != digest
    assert client.post("/api/data/import", json={**body, "sha256": again["sha256"]}).status_code == 200
    assert deps.settings.get("language") == "en"


def test_inspection_and_publication_never_reopen_the_path_after_copying(env, tmp_path, monkeypatch):
    deps, _, client = env
    source = appdb.export_data(deps.conn, tmp_path / "export.db")
    reviewed = source.read_bytes()
    before = appdb.count_rows(deps.conn)
    deps.conn.execute("DELETE FROM events WHERE name = ?", (demo.ATLAS,))
    other = appdb.export_data(deps.conn, tmp_path / "other.db")
    assert appdb.count_rows(deps.conn) != before
    validate = appdb.validate_import_source

    def replace_after_check(path):
        validate(path)
        shutil.copyfile(other, source)

    monkeypatch.setattr(appdb, "validate_import_source", replace_after_check)
    body = {"path": str(source)}
    checked = client.post("/api/data/inspect", json=body).json()
    assert checked["then"] == before
    assert checked["sha256"] == hashlib.sha256(reviewed).hexdigest()
    source.write_bytes(reviewed)
    answer = client.post("/api/data/import", json={**body, "sha256": checked["sha256"]})
    assert answer.status_code == 200 and source.read_bytes() != reviewed
    assert appdb.count_rows(deps.conn) == before


@pytest.fixture
def wal(env):
    """As Rekordbox keeps it: the last changes wait in a file of their own."""
    deps, collection, client = env
    shutil.rmtree(deps.backups_root)
    with closing(sqlite3.connect(collection)) as db:
        db.execute("PRAGMA journal_mode = WAL")
        db.execute("PRAGMA wal_autocheckpoint = 0")
        db.execute("UPDATE djmdContent SET rb_local_deleted = 1 WHERE ID LIKE 'names-%'")
        db.commit()
        made = backup.create_backup(collection, deps.backups_root, retention=0, app_db_path=deps.app_db_path)
        made.rename(made.with_name(GOOD))
        db.execute("UPDATE djmdContent SET rb_local_deleted = 0 WHERE ID LIKE 'names-%'")
        db.commit()
        yield deps, client, db


def test_the_changes_that_wait_beside_the_database_are_checked_and_restored_too(wal):
    deps, client, db = wal
    before = _files(deps.backups_root)
    assert any(name.endswith("-wal") for name in before)
    found = _check(client, GOOD).json()
    assert found["now"]["tracks"] - found["then"]["tracks"] == 3 and found["live"] is False
    assert _files(deps.backups_root) == before
    db.close()
    assert client.post(f"/api/doctor/backups/{GOOD}/restore").status_code == 200
    after = _check(client, GOOD).json()
    assert after["live"] is True and after["now"] == after["then"] == found["then"]


def test_equal_totals_do_not_hide_what_changes(env):
    _, collection, client = env
    found = _check(client, GOOD).json()
    assert found["changed"] == 3
    with closing(sqlite3.connect(collection)) as db, db:
        ids = [row[0] for row in db.execute("SELECT ID FROM djmdContent WHERE ID NOT LIKE 'names-%' LIMIT 2")]
        db.execute("UPDATE djmdContent SET Title = 'Corrected' WHERE ID = ?", ids[:1])
        db.execute("UPDATE djmdContent SET FolderPath = 'spotify:track:1' WHERE ID = ?", ids[1:])
    again = _check(client, GOOD).json()
    assert again["changed"] == 5
    # as in Collection, a streaming reference is not a track of the collection
    assert found["now"]["tracks"] - again["now"]["tracks"] == 1


def test_restore_counts_each_track_once_across_cues_and_repeated_playlist_entries(env):
    _, collection, client = env
    assert client.post(f"/api/doctor/backups/{GOOD}/restore").is_success

    def changed():
        check = _check(client, GOOD).json()
        assert check["now"] == check["then"]
        return check["changed"]

    assert changed() == 0
    with closing(sqlite3.connect(collection)) as db:
        # Neither the starts nor the number of cues changed.
        with db:
            db.execute("UPDATE djmdCue SET OutMsec = 8500 WHERE ID = 'cargo-a-0'")
            db.execute("UPDATE djmdCue SET Comment = 'Drop' WHERE ID = 'verre-a-0'")
        assert changed() == 2
        with db:
            db.execute("UPDATE djmdCue SET Kind = 4, ActiveLoop = 1 WHERE ID = 'cargo-a-1'")
            db.execute("UPDATE djmdCue SET Color = 5 WHERE ID = 'verre-b-0'")
        assert changed() == 3
        # Club has eight positions. Two refer to absent library tracks and
        # cargo-b occurs twice. Five tracks move, plus verre-b outside Club.
        with db:
            db.execute("UPDATE djmdSongPlaylist SET TrackNo = 9 - TrackNo WHERE PlaylistID = 'club'")
        assert changed() == 6
        with db:
            db.execute("UPDATE djmdSongPlaylist SET TrackNo = 9 - TrackNo WHERE PlaylistID = 'club'")
            db.execute("UPDATE djmdSongPlaylist SET TrackNo = 9 WHERE ID = 'club-8'")
        assert changed() == 4  # only the second occurrence of cargo-b moved


def test_restore_compares_live_names_and_ignores_sync_bookkeeping(env):
    _, collection, client = env
    assert client.post(f"/api/doctor/backups/{GOOD}/restore").is_success
    with closing(sqlite3.connect(collection)) as db:
        with db:
            for table in ("djmdContent", "djmdCue", "djmdSongMyTag", "djmdSongPlaylist"):
                db.execute(f"UPDATE {table} SET updated_at = '2026-12-25', usn = 47, rb_local_usn = 45")
            db.execute("INSERT INTO djmdCue (ID, ContentID, InMsec, rb_local_deleted)"
                       " VALUES ('deleted', 'verre-b', 10, 1)")
        assert _check(client, GOOD).json()["changed"] == 0
        with db:
            db.execute("UPDATE djmdMyTag SET Name = 'Favourite' WHERE Name = 'Favoris'")
        assert _check(client, GOOD).json()["changed"] == 1
        with db:
            db.execute("UPDATE djmdPlaylist SET Name = 'New Club' WHERE ID = 'club'")
        assert _check(client, GOOD).json()["changed"] == 5


def test_comparison_preserves_duplicate_cues_and_follows_metadata_references(env, tmp_path):
    _, collection, _ = env
    with closing(sqlite3.connect(collection)) as db:
        with db:
            db.execute("INSERT INTO djmdGenre (ID, Name, rb_local_deleted) VALUES ('g', 'Soul', 0)")
            db.execute("UPDATE djmdContent SET GenreID = 'g' WHERE ID = 'loin'")
        original = shutil.copyfile(collection, tmp_path / "original.db")
        # Rebuilding a cue leaves its meaning intact. A second identical
        # cue does change the track, even with no new start time.
        with db:
            db.execute("UPDATE djmdCue SET ID = 'rebuilt', UUID = 'new' WHERE ID = 'cargo-a-0'")
        assert rb.count_changed(collection, original) == 0
        with db:
            db.execute("INSERT INTO djmdCue (ID, ContentID, InMsec, rb_local_deleted)"
                       " SELECT 'duplicate', ContentID, InMsec, 0 FROM djmdCue WHERE ID = 'rebuilt'")
        assert rb.count_changed(collection, original) == 1
        with db:
            db.execute("UPDATE djmdGenre SET Name = 'Funk' WHERE ID = 'g'")
        assert rb.count_changed(collection, original) == 2


def test_only_an_untouched_database_proves_that_a_restore_did_not_happen(env):
    _, collection, client = env
    before = _check(client, GOOD).json()
    assert _check(client, GOOD).json()["state"] == before["state"]
    assert client.post(f"/api/doctor/backups/{GOOD}/restore").status_code == 200  # answer lost
    with closing(sqlite3.connect(collection)) as db, db:  # then Rekordbox opens
        db.execute("UPDATE djmdContent SET updated_at = '2026-12-23'")
    after = _check(client, GOOD).json()
    assert after["live"] is False and after["state"] != before["state"]


def test_the_folders_of_this_computer_hold_after_a_restore_and_an_import(env, tmp_path):
    deps, collection, client = env
    here = {key: deps.settings.get(key) for key in ("storage_root", "rekordbox_db_path")}
    exported = tmp_path / "data.db"
    deps.settings.update({"storage_root": "/other/Music", "rekordbox_db_path": "/other/master.db",
                          "language": "fr"})
    appdb.export_data(deps.conn, exported)
    deps.settings.update({**here, "language": "en"})
    made = deps.backups_root / GOOD / "syncbox" / "syncbox.db"
    shutil.copyfile(exported, made)
    manifest = made.parents[1] / "manifest.json"
    listed = json.loads(manifest.read_text())
    listed["files"]["syncbox/syncbox.db"] = {"size": made.stat().st_size, "sha256": backup._sha256(made)}
    manifest.write_text(json.dumps(listed))
    for route, body in ((f"doctor/backups/{GOOD}/restore", {}), ("data/import", inspected_import(client, exported))):
        deps.settings.update({"language": "en"})
        assert client.post(f"/api/{route}", json=body).status_code == 200
        assert deps.settings.get("language") == "fr"  # the rest did come back
        assert {key: deps.settings.get(key) for key in here} == here
    assert client.get("/api/doctor/backups").status_code == 200


def test_a_full_disk_does_not_condemn_a_backup(env, monkeypatch):
    _, _, client = env
    full = sqlite3.OperationalError("database or disk is full")
    full.sqlite_errorcode = sqlite3.SQLITE_FULL

    def fail(path):
        raise full

    with monkeypatch.context() as patch:
        patch.setattr(appdb, "_prepare_import", fail)
        answer = _check(client, GOOD)
        assert (answer.status_code, answer.json()["message"]) == (409, "backup_unreadable")
    assert _states(client)[GOOD] == "unchecked"
    assert _check(client, GOOD).json()["verification"] == "verified"


def test_the_engine_answers_while_macos_asks_for_a_folder(env, tmp_path, monkeypatch):
    deps, _, client = env
    free = []

    def ask(**_):
        import threading

        probe = threading.Thread(target=lambda: free.append(deps.lock.acquire(timeout=1) and not deps.lock.release()))
        probe.start()
        probe.join()
        raise PermissionError

    monkeypatch.setattr(api.tempfile, "TemporaryFile", ask)
    for route in ("data", "settings"):
        answer = client.post(f"/api/{route}/export", json={"path": str(tmp_path / "out")})
        assert (answer.status_code, answer.json()["message"]) == (409, "file_access_denied")
    assert free == [True, True]


def test_rekordbox_counts_leave_out_folders_and_deleted_rows(tmp_path):
    import sqlcipher3

    path = tmp_path / "master.db"
    assert rb.count_rows(path) is None
    with closing(sqlcipher3.connect(str(path))) as db:
        db.execute(f"PRAGMA key = '{rb.rekordbox_key()}'")
        db.execute("CREATE TABLE djmdContent (ID, FolderPath, rb_local_deleted)")
        db.execute("CREATE TABLE djmdPlaylist (ID, Attribute, rb_local_deleted)")
        db.executemany("INSERT INTO djmdContent VALUES (?, ?, ?)", [(1, "/a", 0), (2, None, 0), (3, "/c", 1)])
        db.executemany("INSERT INTO djmdPlaylist VALUES (?, ?, ?)", [(1, 0, 0), (2, 1, 0), (3, 4, 0), (4, 0, 1)])
        db.commit()
    assert rb.count_rows(path) == {"tracks": 2, "playlists": 2}


def test_a_backup_without_the_syncbox_database_cannot_be_restored(env):
    deps, _, client = env
    folder = deps.backups_root / GOOD
    shutil.rmtree(folder / "syncbox")
    listed = json.loads((folder / "manifest.json").read_text())
    del listed["files"]["syncbox/syncbox.db"]
    (folder / "manifest.json").write_text(json.dumps(listed))
    assert _check(client, GOOD).json() == {"verification": "invalid", "verified": False}
    assert client.post(f"/api/doctor/backups/{GOOD}/restore").json()["message"] == "backup_invalid"


def test_a_name_rekordbox_holds_twice_is_no_dead_end(env):
    """Its own sync can leave two tags, two links or two playlists alike."""
    from demo.server import Ids, _CollectionSession, _engine

    from syncbox import rb_write

    _, collection, _ = env
    tables = rb_write.tables
    live = lambda query: [row for row in query if not int(row.rb_local_deleted or 0)]  # noqa: E731
    with _CollectionSession(_engine(collection), info={"ids": Ids()}) as db:
        for n, deleted in enumerate((1, 0, 0)):
            state = {**rb_write.NEW_ROW_STATUS, "rb_local_deleted": deleted}
            db.add(tables.DjmdMyTag.create(ID=f"9{n}", UUID=f"c{n}", Name="Mood", Attribute=1, ParentID="root", Seq=n, **state))
            db.add(tables.DjmdMyTag.create(ID=f"8{n}", UUID=f"t{n}", Name="Late", Attribute=0, ParentID="91", Seq=n, **state))
            db.add(tables.DjmdSongMyTag.create(ID=f"7{n}", UUID=f"l{n}", ContentID="x", MyTagID="81", TrackNo=1, **state))
        db.flush()
        tag = rb_write.find_or_create_mytag(db, "Late", "Mood")
        assert (tag.ID, tag.ParentID) == ("81", "91")
        rb_write.tag_content(db, "x", "81")
        links = db.query(tables.DjmdSongMyTag).filter_by(ContentID="x")
        assert len(live(links)) == 2
        rb_write.untag_content(db, "x", "81")
        assert live(links) == []  # one left would keep the tag


def test_a_failed_download_leaves_a_line_and_no_name(tmp_path, caplog):
    from test_api import make_env

    env = make_env(tmp_path)
    env.conn.execute("INSERT INTO acquisition_jobs (scope, ref, title, status, provider)"
                     " VALUES ('event', '99', 'Secret Song', 'running', 'deezer')")
    api._run_acquisition_job(env.deps, 1)
    line = next(record.getMessage() for record in caplog.records if "download 1" in record.getMessage())
    assert "deezer failed" in line and "Secret" not in line
