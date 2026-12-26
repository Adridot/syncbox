"""The reference case of the history, on the demo sets and a disposable
collection: 18 tracks written in order, one of them twice, once only."""

import sqlite3
import time
from contextlib import closing

import pytest
from demo import server as demo
from make_collection import make_collection
from pyrekordbox.masterdb.aux_files import MasterPlaylistXml
from pyrekordbox.masterdb.registry import RekordboxAgentRegistry
from starlette.testclient import TestClient
from test_performances import play as history_play
from test_synthetic_collection import _CollectionSession

from syncbox import api, appdb, performances, rb
from syncbox.safety import process_guard


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("TZ", "Europe/Paris")
    time.tzset()
    monkeypatch.setattr(process_guard, "is_rekordbox_running", lambda: False)
    monkeypatch.setattr(RekordboxAgentRegistry, "__enabled__", True)  # restored afterwards
    deps = demo.deps_in(tmp_path, writable=True)
    collection = tmp_path / "collection.db"
    demo.use_collection(collection, patch=monkeypatch.setattr)
    demo.play_sets(deps, collection)
    client = TestClient(api.build_app(deps), base_url="http://127.0.0.1")
    size = {one["track_count"]: one for one in client.get("/api/performances").json()["performances"]}
    yield deps, collection, client, size[18]
    monkeypatch.undo()
    time.tzset()


def _playlists(collection):
    with closing(sqlite3.connect(collection)) as db:
        return {
            name: [row[0] for row in db.execute(
                "SELECT ContentID FROM djmdSongPlaylist WHERE PlaylistID = ? ORDER BY TrackNo", (key,))]
            for key, name in db.execute(
                "SELECT ID, Name FROM djmdPlaylist WHERE Attribute = 0 AND rb_local_deleted = 0")
        }


def _url(one):
    return f"/api/performances/{one['id']}/export-playlist"


def test_repeated_plays_survive_an_encrypted_export_and_restore(tmp_path, monkeypatch):
    """Use the production playlist writer and reopen SQLCipher after each operation."""
    make_collection(tmp_path)
    collection = tmp_path / "master.db"
    app = tmp_path / "syncbox.db"
    monkeypatch.setattr(process_guard, "is_rekordbox_running", lambda: False)
    deps = api.Deps(appdb.open_app_db(app), app_db_path=app)
    deps.settings.update({"rekordbox_db_path": str(collection), "storage_root": str(tmp_path)})
    client = TestClient(api.build_app(deps), base_url="http://127.0.0.1")
    order = ["2", "3", "2"]
    try:
        performances.ingest(deps.conn, [
            history_play(f"play-{n}", "set", f"2026-12-18 20:0{n}:00", track_no=n, content_id=track)
            for n, track in enumerate(order, 1)
        ])
        performances.rebuild(deps.conn)
        [one] = performances.list_performances(deps.conn)
        performance = f"/api/performances/{one['id']}"
        plan = client.get(_url(one)).json()
        assert [row["content_id"] for row in plan["tracks"]] == order
        assert client.post(_url(one), json={"plan": plan}).json()["tracks"] == 3
        # A change in Syncbox alone lets us check both halves of each restore.
        assert client.patch(performance, json={"favorite": True}).json()["favorite"] == 1

        def entries():
            with closing(rb.open_readonly(collection)) as db:
                return db.execute(
                    "SELECT s.TrackNo, s.ContentID FROM djmdPlaylist p "
                    "JOIN djmdPlaylist f ON f.ID = p.ParentID "
                    # An empty playlist must fail the restore check too.
                    "LEFT JOIN djmdSongPlaylist s ON s.PlaylistID = p.ID AND s.rb_local_deleted = 0 "
                    "WHERE p.Name = ? AND f.Name = ? AND p.rb_local_deleted = 0 "
                    "AND f.rb_local_deleted = 0 ORDER BY s.TrackNo",
                    (plan["playlist"], plan["folder"]),
                ).fetchall()

        expected = list(enumerate(order, 1))
        assert entries() == expected
        backups = "/api/doctor/backups"
        [before] = client.get(backups).json()["backups"]
        check = client.get(f"{backups}/{before['name']}/check").json()
        assert check["verified"] and check["changed"] == 2  # two tracks, three positions
        assert check["now"]["playlists"] == check["then"]["playlists"] + 1
        restored = client.post(f"{backups}/{before['name']}/restore").json()
        assert entries() == []
        assert client.get(performance).json()["favorite"] == 0
        undo = f"{backups}/{restored['pre_restore_snapshot']}"
        assert client.get(f"{undo}/check").json()["verified"]
        assert client.post(f"{undo}/restore").is_success
        assert entries() == expected
        assert client.get(performance).json()["favorite"] == 1
    finally:
        client.close()
        deps.conn.close()


def test_the_set_is_written_in_order_with_its_repeats_and_without_what_is_gone(env):
    _, collection, client, one = env
    plan = client.get(_url(one)).json()
    assert (plan["folder"], plan["playlist"]) == ("Historiques", "2026-12-18 - Prestation")
    actions = [t["action"] for t in plan["tracks"]]
    assert len(actions) == 18
    assert {n: a for n, a in enumerate(actions, 1) if a != "keep"} == {5: "missing", 8: "revive"}
    assert _playlists(collection) == {}  # reading the plan wrote nothing

    done = client.post(_url(one), json={"plan": plan})
    assert done.json() == {"playlist": plan["playlist"], "folder": "Historiques", "tracks": 17}
    written = _playlists(collection)[plan["playlist"]]
    assert written == [t["content_id"] for t in plan["tracks"] if t["action"] != "missing"]
    assert written.count("played-0") == 2
    with closing(sqlite3.connect(collection)) as db:  # the streamed one shows again, the lost one does not
        assert db.execute("SELECT ID, rb_local_deleted FROM djmdContent WHERE ID IN ('played-4', 'played-7')"
                          " ORDER BY ID").fetchall() == [("played-4", 1), ("played-7", 0)]


def test_only_the_plan_that_was_read_is_written(env):
    deps, collection, client, one = env
    plan = client.get(_url(one)).json()
    assert client.post(_url(one), json={}).status_code == 409  # nothing was read

    with closing(sqlite3.connect(collection)) as db, db:
        db.execute("UPDATE djmdContent SET rb_local_deleted = 1 WHERE ID = 'played-2'")
    refused = client.post(_url(one), json={"plan": plan})
    assert (refused.status_code, refused.json()["error"]) == (409, "stale_snapshot")
    assert _playlists(collection) == {}

    # the same file is known to come from Spotify: it goes in as a stream
    deps.conn.execute(
        "INSERT INTO event_tracks (event_id, spotify_track_id, content_id) VALUES (1, 'sp', 'played-2')")
    again = client.get(_url(one)).json()
    assert again["tracks"][2]["action"] == "stream"
    assert again["tracks"][2]["spotify_track_id"] == "sp"
    # that very track: another one was not reviewed either
    deps.conn.execute("UPDATE event_tracks SET spotify_track_id = 'other' WHERE content_id = 'played-2'")
    assert client.post(_url(one), json={"plan": again}).json()["error"] == "stale_snapshot"
    deps.conn.execute("UPDATE event_tracks SET spotify_track_id = 'sp' WHERE content_id = 'played-2'")
    assert client.post(_url(one), json={"plan": again}).json()["tracks"] == 17
    with closing(sqlite3.connect(collection)) as db:
        assert db.execute("SELECT FolderPath, rb_local_deleted FROM djmdContent WHERE ID = ?",
                          (_playlists(collection)[again["playlist"]][2],)).fetchone() == ("spotify:track:sp", 0)
    # sent twice, or after an answer that got lost: never a second playlist
    assert client.post(_url(one), json={"plan": again}).status_code == 409
    assert list(_playlists(collection)) == [again["playlist"]]
    assert client.get(_url(one)).json()["playlist"] == f"{again['playlist']} (2)"


def test_a_collection_that_moves_during_the_last_check_is_not_written(env, monkeypatch):
    _, collection, client, one = env
    plan = client.get(_url(one)).json()
    computed = api._performance_export

    def then_moves(deps, request):
        found = computed(deps, request)
        with closing(sqlite3.connect(collection)) as db, db:
            db.execute("UPDATE djmdContent SET rb_local_deleted = 1 WHERE ID = 'played-2'")
        return found

    monkeypatch.setattr(api, "_performance_export", then_moves)
    assert client.post(_url(one), json={"plan": plan}).json()["error"] == "stale_snapshot"
    assert _playlists(collection) == {}


@pytest.mark.parametrize("durable", [True, False])
def test_an_error_around_the_commit_says_what_the_collection_holds(env, monkeypatch, durable):
    _, collection, client, one = env
    plan = client.get(_url(one)).json()
    commit = _CollectionSession.commit

    def fails(self):  # pyrekordbox saves the playlist XML once the database is committed
        if durable:
            commit(self)
        raise PermissionError("masterPlaylists6.xml")

    monkeypatch.setattr(_CollectionSession, "commit", fails)
    answer = client.post(_url(one), json={"plan": plan})
    assert answer.status_code == (200 if durable else 500)
    assert list(_playlists(collection)) == ([plan["playlist"]] if durable else [])


def test_whether_a_plan_was_written_does_not_depend_on_the_name_of_the_set(env):
    _, _, client, one = env
    plan = client.get(_url(one)).json()

    def written():
        return client.get(_url(one), params={"written": plan["playlist"]}).json()

    client.patch(f"/api/performances/{one['id']}", json={"name": "Other"})
    assert client.get(_url(one)).json()["playlist"] != plan["playlist"]
    assert written() == {"written": False}
    client.patch(f"/api/performances/{one['id']}", json={"name": ""})
    assert client.post(_url(one), json={"plan": plan}).status_code == 200
    assert written() == {"written": True}


def test_a_plan_can_be_read_but_not_written_while_rekordbox_is_open(env, monkeypatch):
    _, collection, client, one = env
    monkeypatch.setattr(process_guard, "is_rekordbox_running", lambda: True)
    plan = client.get(_url(one))
    assert plan.status_code == 200
    assert client.post(_url(one), json={"plan": plan.json()}).status_code == 423
    assert _playlists(collection) == {}


def test_a_deleted_folder_comes_back_with_the_playlist(env):
    _, collection, client, one = env
    client.post(_url(one), json={"plan": client.get(_url(one)).json()})
    with closing(sqlite3.connect(collection)) as db, db:
        db.execute("UPDATE djmdPlaylist SET rb_local_deleted = 1")
    plan = client.get(_url(one)).json()
    assert plan["playlist"] == "2026-12-18 - Prestation"
    assert client.post(_url(one), json={"plan": plan}).status_code == 200
    with closing(sqlite3.connect(collection)) as db:
        assert db.execute(
            "SELECT COUNT(*) FROM djmdPlaylist WHERE Attribute = 1 AND rb_local_deleted = 0").fetchone()[0] == 1


def test_a_deleted_folder_comes_back_as_a_new_one_would(env, monkeypatch, tmp_path):
    _, collection, client, one = env
    path = tmp_path / "masterPlaylists6.xml"
    path.write_text('<MASTER_PLAYLIST Version="3.0.0" AutomaticSync="0"><PRODUCT Version="7"/><PLAYLISTS/>'
                    "</MASTER_PLAYLIST>")
    xml = MasterPlaylistXml(path)
    monkeypatch.setattr(_CollectionSession, "playlist_xml", xml)
    demo_ids = iter(range(1000, 2000))  # the file only takes numbers
    monkeypatch.setattr(_CollectionSession, "generate_unused_id", lambda self, table: next(demo_ids))
    client.post(_url(one), json={"plan": client.get(_url(one)).json()})
    with closing(sqlite3.connect(collection)) as db, db:
        folder = db.execute("SELECT ID FROM djmdPlaylist WHERE Name = 'Historiques'").fetchone()[0]
        db.execute("UPDATE djmdPlaylist SET rb_local_deleted = 1 WHERE Name = 'Historiques'")
        # Rekordbox drops the node, and gives the place to the next one
        db.execute("INSERT INTO djmdPlaylist (ID, Name, ParentID, Attribute, Seq, rb_local_deleted)"
                   " VALUES ('999', 'Next', 'root', 1, 1, 0)")
    xml.remove(folder)
    assert client.post(_url(one), json={"plan": client.get(_url(one)).json()}).status_code == 200
    nodes = {node["Id"]: node["ParentId"] for node in xml.get_playlists()}
    assert nodes[f"{int(folder):X}"] == "0"
    assert set(nodes.values()) <= {"0", *nodes}
    with closing(sqlite3.connect(collection)) as db:
        places = [row[0] for row in db.execute(
            "SELECT Seq FROM djmdPlaylist WHERE ParentID = 'root' AND rb_local_deleted = 0")]
    assert len(places) == len(set(places)) >= 2


def test_the_folder_in_use_wins_over_a_deleted_one_of_the_same_name(env):
    _, collection, client, one = env
    first = client.get(_url(one)).json()
    client.post(_url(one), json={"plan": first})
    with closing(sqlite3.connect(collection)) as db, db:
        db.execute("INSERT INTO djmdPlaylist (ID, Name, ParentID, Attribute, Seq, rb_local_deleted)"
                   " VALUES ('0', 'Historiques', 'root', 1, 1, 1)")
    again = client.get(_url(one)).json()
    assert again["playlist"] == f"{first['playlist']} (2)"
    assert client.post(_url(one), json={"plan": again}).json()["playlist"] == again["playlist"]
    with closing(sqlite3.connect(collection)) as db:
        assert db.execute("SELECT COUNT(DISTINCT ParentID), MIN(ParentID) != '0' FROM djmdPlaylist"
                          " WHERE Name LIKE '2026-12-18%'").fetchone() == (1, 1)


def test_the_name_and_the_date_typed_by_the_user_name_the_playlist(env):
    _, _, client, one = env
    client.patch(f"/api/performances/{one['id']}", json={"name": "Mine", "played_on": "2026-08-01"})
    assert client.get(_url(one)).json()["playlist"] == "2026-08-01 - Mine"


def test_a_set_with_nothing_left_is_not_an_empty_playlist(env):
    _, collection, client, one = env
    with closing(sqlite3.connect(collection)) as db, db:
        db.execute("UPDATE djmdContent SET rb_local_deleted = 1, FolderPath = '/gone.wav'")
    plan = client.get(_url(one)).json()
    assert {track["action"] for track in plan["tracks"]} == {"missing"}
    assert client.post(_url(one), json={"plan": plan}).json()["error"] == "conflict"
    assert _playlists(collection) == {}


def test_a_cut_export_leaves_a_line_without_any_name(env, monkeypatch, caplog):
    _, _, client, one = env
    plan = client.get(_url(one)).json()

    def cut(self):
        raise SystemExit

    monkeypatch.setattr(_CollectionSession, "commit", cut)
    with caplog.at_level("INFO", logger="syncbox.api"), pytest.raises(BaseException):
        client.post(_url(one), json={"plan": plan})
    [line] = [one.getMessage() for one in caplog.records if "history export" in one.getMessage()]
    assert line == f"Writing history export: set {one['id']}, 17 tracks, 1 revived, 0 streamed, 1 missing"


def test_a_favorite_is_kept_and_stays_reversible(env):
    _, _, client, one = env
    path = f"/api/performances/{one['id']}"
    assert one["favorite"] == 0
    assert client.patch(path, json={"favorite": True}).json()["favorite"] == 1
    assert client.patch(path, json={"favorite": 1}).status_code == 400
    assert next(p for p in client.get("/api/performances").json()["performances"]
                if p["id"] == one["id"])["favorite"] == 1
    assert client.patch(path, json={"favorite": False}).json()["favorite"] == 0


def test_a_set_that_starts_earlier_than_known_keeps_what_was_typed(tmp_path):
    conn = appdb.open_app_db(tmp_path / "app.db")

    def play(session, minute):
        return {"uuid": f"{session}{minute}", "rb_history_id": session, "rb_history_name": "",
                "content_id": None, "track_no": minute, "title": None, "artist": None,
                "spotify_track_id": None, "played_at": f"2026-12-18 22:{minute:02}:00"}

    performances.ingest(conn, [play("b", 30), play("b", 40)])
    performances.rebuild(conn)
    conn.execute("UPDATE performances SET name = 'Mine', favorite = 1, hidden = 1")
    before = performances.list_performances(conn, include_hidden=True)[0]
    # the first half was played on another session, and arrives later
    performances.ingest(conn, [play("a", 10), play("a", 20)])
    performances.rebuild(conn)
    [after] = performances.list_performances(conn, include_hidden=True)
    assert [after[k] for k in ("id", "name", "favorite", "hidden", "track_count")] == [
        before["id"], "Mine", 1, 1, 4]


def test_the_name_has_the_day_the_list_shows_where_it_was_played(env, monkeypatch):
    _, _, client, one = env  # 22:17 UTC on the 18th
    for zone, day in (("Asia/Tokyo", "2026-12-19"), ("America/New_York", "2026-12-18")):
        monkeypatch.setenv("TZ", zone)
        time.tzset()
        assert client.get(_url(one)).json()["playlist"] == f"{day} - Prestation"
