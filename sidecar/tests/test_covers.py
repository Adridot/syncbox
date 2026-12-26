"""The artwork of a track is the one of its own album, wherever it is shown."""

import logging
import sqlite3
import threading
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from test_api import inspected_import, make_env
from test_library_service import item, playlist_payload
from test_spotify import api_ok, make_client, token_response

from syncbox import __main__, api, appdb, events_service, library_service, performances, repos, spotify
from syncbox.spotify import SpotifyApiError

FOLLOWED, PLAYED, PRIVATE = "A" * 22, "B" * 22, "C" * 22


def art(name):
    return f"https://i.scdn.co/image/{name}"


def with_art(track_id):
    entry = item(track_id, f"Song {track_id}", "Artist")
    entry["item"]["album"] = {"images": [{"url": art("wide")}, {"url": art(track_id)}]}
    return entry


class Catalogue:
    """Every track has the artwork named after it. ``errors``: what is raised
    for a playlist or a track, by its id."""

    def __init__(self, **playlists):
        self.playlists, self.asked, self.errors = playlists, [], {}

    def get(self, path, **_):
        self.asked.append(path)
        if path.startswith("/tracks?ids="):
            ids = path.removeprefix("/tracks?ids=").split(",")
            for track_id in ids:
                if track_id in self.errors:
                    raise self.errors[track_id]
            return {"tracks": [with_art(i)["item"] for i in ids]}
        kind, wanted = path.strip("/").split("/")
        if wanted in self.errors:
            raise self.errors[wanted]
        if kind == "tracks":
            return with_art(wanted)["item"]
        if wanted not in self.playlists:
            raise SpotifyApiError(404, "Spotify resource not found")
        return playlist_payload([with_art(i) for i in self.playlists[wanted]])


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(api, "COVERS_PAUSE", 0)
    monkeypatch.setattr(api.random, "shuffle", lambda ids: None)
    made = make_env(
        tmp_path,
        spotify_client=Catalogue(**{FOLLOWED: ["t1", "t2"], PLAYED: ["e1", "new"]}),
        spotify_auth=SimpleNamespace(connected=lambda: True, disconnect=lambda: None),
    )
    yield made
    made.client.close()
    made.conn.close()


def track(track_id, status="matched", **more):
    return {"spotify_track_id": track_id, "title": track_id, "status": status, **more}


def played(conn, uuid, **more):
    row = {"uuid": uuid, "rb_history_id": "h", "rb_history_name": "", "content_id": None, "track_no": 1,
           "title": "T", "artist": "A", "spotify_track_id": None, "played_at": f"2026-01-01 20:00:0{uuid}"}
    performances.ingest(conn, [row | more])


def covers(conn, table):
    return dict(conn.execute(f"SELECT spotify_track_id, cover_url FROM {table}"))


def test_a_sync_keeps_the_artwork_and_the_list_gives_it(env):
    source = repos.add_source(env.conn, FOLLOWED)
    for _ in range(2):  # the second one finds the playlist unchanged
        source = repos.get_source(env.conn, source["id"])
        library_service.sync_one_source(
            env.conn, env.deps.spotify_client, env.cache, env.storage, source)
        shown = env.client.get("/api/library/tracks").json()["tracks"]
        assert {t["spotify_track_id"]: t["cover_url"] for t in shown} == {"t1": art("t1"), "t2": art("t2")}


def test_a_track_that_leaves_its_playlist_keeps_its_artwork(env):
    source = repos.add_source(env.conn, FOLLOWED)
    for left in (["t1", "t2"], ["t2"]):
        env.deps.spotify_client.playlists[FOLLOWED] = left
        env.conn.execute("UPDATE sources SET snapshot_id = NULL")  # it did change
        library_service.sync_one_source(
            env.conn, env.deps.spotify_client, env.cache, env.storage, repos.get_source(env.conn, source["id"]))
    [status] = env.conn.execute("SELECT status FROM library_tracks WHERE spotify_track_id = 't1'").fetchone()
    assert status == "removed_from_source"
    assert covers(env.conn, "library_tracks") == {"t1": art("t1"), "t2": art("t2")}


def test_an_address_from_elsewhere_is_never_given_to_the_interface(env):
    source = repos.add_source(env.conn, FOLLOWED, cover_url="https://evil.example/playlist.jpg")
    repos.add_source(env.conn, PRIVATE, cover_url=art("playlist"))
    sources = env.client.get("/api/sources").json()["sources"]
    assert [item["cover_url"] for item in sources] == [None, art("playlist")]
    repos.replace_source_tracks(
        env.conn, source["id"], [track("t1", content_id="1", cover_url="https://evil.example/a.jpg")])
    played(env.conn, "1", content_id="1")
    performances.rebuild(env.conn)
    [shown] = env.client.get("/api/library/tracks").json()["tracks"]
    assert shown["cover_url"] is None
    assert performances.live_status(env.conn)["tracks"][0]["cover_url"] is None


def test_what_was_there_before_gets_its_own_artwork_and_nothing_else_moves(env):
    repos.add_source(env.conn, PRIVATE)  # first, and it cannot be read
    repos.replace_source_tracks(env.conn, 1, [track("p1")])
    source = repos.add_source(env.conn, FOLLOWED)
    repos.replace_source_tracks(env.conn, source["id"], [track("t1"), track("t2", "ignored")])
    event = events_service.create_event(env.conn, env.storage, "Night", spotify_playlist_id=PLAYED)
    for track_id, origin in (("e1", "playlist"), ("linked", "manual")):
        events_service.add_track(env.conn, event, spotify_track_id=track_id, origin=origin,
                                 resolver=lambda i: {"title": i, "artist": "Artist"})
    played(env.conn, "1", spotify_track_id="streamed")

    def rest():
        return [
            [{k: v for k, v in dict(row).items() if k != "cover_url"}
             for row in env.conn.execute(f"SELECT * FROM {table}")]
            for table in ("sources", "library_tracks", "events", "event_tracks", "plays")
        ]

    before = rest()
    api.fill_covers(env.deps)
    assert covers(env.conn, "library_tracks") == {i: art(i) for i in ("p1", "t1", "t2")}
    assert covers(env.conn, "event_tracks") == {"e1": art("e1"), "linked": art("linked")}  # not "new"
    assert covers(env.conn, "plays") == {"streamed": art("streamed")}
    assert rest() == before

    # what has its artwork is not asked for again
    env.deps.spotify_client.asked.clear()
    api.fill_covers(env.deps)
    assert env.deps.spotify_client.asked == []


def test_nothing_is_asked_without_a_session(env):
    repos.add_source(env.conn, FOLLOWED)
    repos.replace_source_tracks(env.conn, 1, [track("t1")])
    env.deps.spotify_auth.connected = lambda: False
    api.fill_covers(env.deps)
    assert env.deps.spotify_client.asked == []


@pytest.mark.parametrize("interrupt", [None, "quit", "disconnect"])
def test_each_playlist_page_waits_and_checks_the_session(env, monkeypatch, interrupt):
    source = repos.add_source(env.conn, FOLLOWED)
    repos.replace_source_tracks(env.conn, source["id"], [track("t1"), track("t2"), track("t3")])
    first = f"/playlists/{FOLLOWED}"
    calls = []

    def wait(seconds):
        assert not env.deps.lock._is_owned()
        calls.append(seconds)
        return env.deps.stopping.is_set()

    def get(path):
        assert not env.deps.lock._is_owned()
        calls.append(path)
        if path == "page2":
            if interrupt == "quit":
                env.deps.stopping.set()
            elif interrupt == "disconnect":
                assert env.client.delete("/api/spotify/session").status_code == 200
        if path == first:
            return playlist_payload([with_art("t1")], next_url="page2")
        if path == "page2":
            return {"items": [with_art("t2")], "next": "page3"}
        return {"items": [with_art("t3")], "next": None}

    monkeypatch.setattr(api, "COVERS_PAUSE", 1.0)
    monkeypatch.setattr(env.deps.stopping, "wait", wait)
    env.deps.spotify_client.get = get
    if interrupt == "disconnect":
        with pytest.raises(api._PlaylistSessionChanged):
            api.fill_covers(env.deps)
        assert covers(env.conn, "library_tracks") == {}
    else:
        api.fill_covers(env.deps)
        assert calls == [1.0, first, 1.0, "page2"] + ([] if interrupt else [1.0, "page3"])
        assert covers(env.conn, "library_tracks") == {
            key: None if interrupt else art(key) for key in ("t1", "t2", "t3")
        }
    if interrupt:
        assert "page3" not in calls


def test_a_rate_limit_on_a_later_page_stops_the_fill_and_blocks_other_calls(env):
    source = repos.add_source(env.conn, FOLLOWED)
    repos.replace_source_tracks(env.conn, source["id"], [track("t1")])
    page = playlist_payload([with_art("t1")], next_url=f"{spotify.API_BASE}/playlists/{FOLLOWED}/items")
    client, transport, sleeps = make_client(api_ok(page), (429, {"Retry-After": "5"}, b"{}"))
    env.deps.spotify_client = client
    with pytest.raises(SpotifyApiError) as limited:
        api.fill_covers(env.deps)
    assert limited.value.status_code == 429
    with pytest.raises(SpotifyApiError) as blocked:
        client.get("/me/playlists")
    assert blocked.value.status_code == 429
    assert len(transport.calls) == 2
    assert sleeps == []
    assert covers(env.conn, "library_tracks") == {"t1": None}


def stream(conn, count):
    """``count`` streamed plays, in the order their tracks are asked for."""
    ids = [f"s{n:03}" for n in range(count)]
    for n, track_id in enumerate(ids):
        played(conn, str(n), spotify_track_id=track_id, played_at="2026-01-01 20:00:00")
    return ids


def batch(ids):
    return "/tracks?ids=" + ",".join(ids)


def test_disconnect_during_the_pause_after_token_refresh_cancels_the_retry(env, monkeypatch):
    ids = stream(env.conn, 2)
    client, transport, _ = make_client((401, {}, b""), token_response())
    env.deps.spotify_client = client

    def wait(seconds):
        if transport.calls:
            assert env.client.delete("/api/spotify/session").status_code == 200
        return False

    monkeypatch.setattr(env.deps.stopping, "wait", wait)
    with pytest.raises(api._PlaylistSessionChanged):
        api.fill_covers(env.deps)
    assert [call["url"] for call in transport.calls] == [spotify.API_BASE + batch(ids), spotify.TOKEN_URL]
    assert covers(env.conn, "plays") == dict.fromkeys(ids)


def test_a_thousand_missing_covers_take_ten_requests(env):
    ids = stream(env.conn, 1000)
    played(env.conn, "again", spotify_track_id=ids[0], played_at="2026-01-02 20:00:00")
    api.fill_covers(env.deps)
    assert env.deps.spotify_client.asked == [batch(ids[n:n + 100]) for n in range(0, 1000, 100)]
    assert covers(env.conn, "plays") == {i: art(i) for i in ids}
    assert env.conn.execute("SELECT COUNT(*) FROM plays WHERE cover_url IS NULL").fetchone()[0] == 0


def test_batch_keeps_null_slots_and_rejects_untrusted_or_mismatched_covers(env):
    ids = stream(env.conn, 6)
    tracks = [with_art(i)["item"] for i in ids]
    tracks[1] = None
    tracks[2]["album"]["images"] = [{"url": "https://evil.example/cover"}]
    tracks[3]["id"] = "another"
    tracks[4]["album"]["images"] = [None]
    client, transport, _ = make_client(api_ok({"tracks": tracks}))
    env.deps.spotify_client = client
    api.fill_covers(env.deps)
    assert [call["url"] for call in transport.calls] == [spotify.API_BASE + batch(ids)]
    assert covers(env.conn, "plays") == {
        i: art(i) if i in (ids[0], ids[5]) else None for i in ids
    }


def test_a_truncated_batch_cannot_shift_covers_to_other_tracks(env):
    ids = stream(env.conn, 3)
    tracks = [with_art(i)["item"] for i in ids[1:]]
    env.deps.spotify_client, transport, _ = make_client(api_ok({"tracks": tracks}))
    with pytest.raises(ValueError, match="invalid_spotify_track_batch"):
        api.fill_covers(env.deps)
    assert len(transport.calls) == 1
    assert covers(env.conn, "plays") == dict.fromkeys(ids)


@pytest.mark.parametrize("error", [
    SpotifyApiError(401, "no"), SpotifyApiError(403, "no"), SpotifyApiError(429, "no"),
    SpotifyApiError(500, "no"), TimeoutError()])
def test_a_refusal_ends_the_run_and_keeps_what_came_before(env, monkeypatch, error):
    monkeypatch.setattr(spotify, "_default_transport", lambda *_, **__: pytest.fail("oEmbed has no artwork"))
    ids = stream(env.conn, 210)
    client = env.deps.spotify_client
    client.errors = {ids[160]: error}
    with pytest.raises(type(error)):
        api.fill_covers(env.deps)
    assert client.asked == [batch(ids[:100]), batch(ids[100:200])]
    assert {i for i, cover in covers(env.conn, "plays").items() if cover} == set(ids[:100])


@pytest.mark.parametrize("status", [400, 404])
def test_rejected_batch_falls_back_to_paced_individual_reads(env, status):
    ids = stream(env.conn, 3)
    env.deps.spotify_client.errors = {ids[1]: SpotifyApiError(status, "gone")}
    waits = []
    env.deps.stopping = SimpleNamespace(wait=waits.append, is_set=lambda: False)
    api.fill_covers(env.deps)
    assert env.deps.spotify_client.asked == [batch(ids), *(f"/tracks/{i}" for i in ids)]
    assert len(waits) == 4
    assert covers(env.conn, "plays") == {ids[0]: art(ids[0]), ids[1]: None, ids[2]: art(ids[2])}


@pytest.mark.parametrize("error, stops", [
    (library_service.ConflictError("spotify_playlist_unreadable"), False),
    (SpotifyApiError(403, "private"), False),
    (SpotifyApiError(500, "down"), False),
    (SpotifyApiError(401, "signed out"), True),
    (SpotifyApiError(429, "limit", "QUOTA_EXCEEDED"), True),
    (TimeoutError(), True),
])
def test_one_playlist_that_fails_does_not_hold_back_the_others(env, error, stops):
    for playlist, track_id in ((FOLLOWED, "t1"), (PLAYED, "e1")):
        source = repos.add_source(env.conn, playlist)
        repos.replace_source_tracks(env.conn, source["id"], [track(track_id)])
    client = env.deps.spotify_client
    client.errors = {FOLLOWED: error}
    if stops:
        with pytest.raises(type(error)):
            api.fill_covers(env.deps)
        assert client.asked == [f"/playlists/{FOLLOWED}"]
    else:  # its missing track is still eligible for a direct lookup
        api.fill_covers(env.deps)
        assert client.asked == [f"/playlists/{FOLLOWED}", f"/playlists/{PLAYED}", "/tracks/t1"]
    assert covers(env.conn, "library_tracks") == {i: None if stops else art(i) for i in ("t1", "e1")}


def test_a_track_its_playlist_gave_without_artwork_is_not_asked_for_again(env, monkeypatch):
    monkeypatch.setattr(library_service, "fetch_playlist", lambda *_: [track("e1", cover_url=None)])
    event = events_service.create_event(env.conn, env.storage, "Night", spotify_playlist_id=PLAYED)
    for track_id, status in (("e1", "matched"), ("out", "removed"), ("left", "removed_upstream")):
        added = events_service.add_track(env.conn, event, spotify_track_id=track_id, origin="playlist",
                                         resolver=lambda i: {"title": i, "artist": "Artist"})
        env.conn.execute("UPDATE event_tracks SET status = ? WHERE id = ?", (status, added["id"]))
    api.fill_covers(env.deps)
    assert env.deps.spotify_client.asked == ["/tracks/left"]


@pytest.mark.parametrize("in_a_playlist", [False, True])
def test_an_answer_that_comes_after_a_disconnect_is_not_stored(env, in_a_playlist):
    played(env.conn, "1", spotify_track_id="t1")
    played(env.conn, "2", spotify_track_id="t2")
    if in_a_playlist:
        repos.add_source(env.conn, FOLLOWED)
        repos.replace_source_tracks(env.conn, 1, [track("t1")])
    env.deps.spotify_auth.session_generation = 0
    answer = env.deps.spotify_client.get

    def get(path, **_):
        assert not env.deps.lock._is_owned()  # the app never waits for Spotify's answer
        env.deps.spotify_auth.session_generation += 1  # what disconnecting does
        assert env.client.delete("/api/spotify/session").status_code == 200
        return answer(path)

    env.deps.spotify_client.get = get
    with pytest.raises(api._PlaylistSessionChanged):
        api.fill_covers(env.deps)
    assert covers(env.conn, "plays") == {"t1": None, "t2": None}


def settle():
    for thread in threading.enumerate():
        if thread.name == "syncbox-covers":
            thread.join(5)


def test_connecting_spotify_fills_the_covers(env):
    played(env.conn, "1", spotify_track_id="streamed")
    calls = []
    env.deps.oauth_listener = SimpleNamespace(start=lambda callback, **_: calls.append(callback))
    env.deps.spotify_auth.begin_authorization = lambda: "https://accounts.spotify.com/authorize"
    env.deps.spotify_auth.handle_callback = lambda params: {"ok": "code" in params}
    assert env.client.get("/api/spotify/authorize").status_code == 200
    calls[0]({"error": "access_denied"})
    settle()
    assert env.deps.spotify_client.asked == []
    calls[0]({"code": "c"})
    settle()
    assert covers(env.conn, "plays") == {"streamed": art("streamed")}


def test_an_imported_database_gets_its_covers(env, tmp_path):
    played(env.conn, "1", spotify_track_id="streamed")
    exported = tmp_path / "all.db"
    appdb.export_data(env.conn, exported)
    assert env.client.post("/api/data/import", json=inspected_import(env.client, exported)).status_code == 200
    settle()
    assert covers(env.deps.conn, "plays") == {"streamed": art("streamed")}
    env.deps.conn.close()


def test_the_log_says_how_a_run_ended_without_naming_anything(env, caplog):
    caplog.set_level(logging.INFO, "syncbox")
    ids = stream(env.conn, 1)
    api.fill_covers(env.deps)
    assert "covers: 1 stored, 0 of 0 playlists asked for (not read: none), 1 of 1 tracks" in caplog.text
    env.conn.execute("UPDATE plays SET cover_url = NULL")
    repos.add_source(env.conn, PRIVATE)
    repos.replace_source_tracks(env.conn, 1, [track("p1")])
    env.deps.spotify_client.errors = {ids[0]: SpotifyApiError(429, "limit", "QUOTA_EXCEEDED")}
    api.start_filling_covers(env.deps)
    settle()
    assert "covers: 0 stored, 1 of 1 playlists asked for (not read: 404), 2 of 2 tracks" in caplog.text
    assert "covers: stopped early (SpotifyApiError" in caplog.text
    assert "status 429, QUOTA_EXCEEDED" in caplog.text
    assert ids[0] not in caplog.text and PRIVATE not in caplog.text


def test_a_played_file_shows_the_artwork_of_the_track_it_is_linked_to(env):
    repos.add_source(env.conn, FOLLOWED)
    followed = [  # the last word: is the link one to trust?
        ("matched", "fuzzy", True),
        ("imported", None, True),
        ("conflict", "fuzzy", False),
        ("ignored", "imported", True),  # here, what it was before
        ("ignored", "conflict", False),
        ("removed_from_source", "isrc", True),
        ("removed_from_source", "manual", True),
        ("removed_from_source", None, True),  # sent to Rekordbox by Syncbox
        ("removed_from_source", "fuzzy", False),  # a match or a guess: it does not say
        ("removed_from_source", "new", False),  # a way to match added later
    ]
    in_event = [
        ("applied", None, True),
        ("ambiguous", None, False),
        ("removed_upstream", "applied", True),
        ("removed_upstream", "ambiguous", False),
    ]
    repos.replace_source_tracks(env.conn, 1, [
        track(f"t{n}", status, content_id=f"t{n}", cover_url=art(f"t{n}"),
              **{"prior_status" if status == "ignored" else "match_method": method})
        for n, (status, method, _) in enumerate(followed)
    ])
    event = events_service.create_event(env.conn, env.storage, "Night")
    for n, (status, prior, _) in enumerate(in_event):
        added = events_service.add_track(env.conn, event, spotify_track_id=f"e{n}", origin="manual",
                                         resolver=lambda i: {"title": i, "artist": "Artist"})
        env.conn.execute(
            "UPDATE event_tracks SET status = ?, prior_status = ?, content_id = ?, cover_url = ? WHERE id = ?",
            (status, prior, f"e{n}", art(f"e{n}"), added["id"]))
    expected = {f"t{n}": trusted for n, (*_, trusted) in enumerate(followed)}
    expected |= {f"e{n}": trusted for n, (*_, trusted) in enumerate(in_event)}
    expected["unknown"] = False
    for n, content_id in enumerate(expected):
        played(env.conn, str(n), content_id=content_id, played_at=f"2026-01-01 20:00:{n:02}")
    performances.rebuild(env.conn)
    shown = {t["content_id"]: t["cover_url"] for t in performances.live_status(env.conn)["tracks"]}
    assert shown == {i: art(i) if trusted else None for i, trusted in expected.items()}


def test_a_track_that_left_its_playlist_still_gets_its_artwork(env):
    repos.add_source(env.conn, FOLLOWED)
    repos.replace_source_tracks(env.conn, 1, [
        track("left", "removed_from_source", content_id="1", match_method="isrc"),
        track("never", "removed_from_source"),  # no file: nothing shows it
    ])
    api.fill_covers(env.deps)
    assert covers(env.conn, "library_tracks") == {"left": art("left"), "never": None}
    assert env.deps.spotify_client.asked == ["/tracks/left"]


def test_a_playlist_with_nothing_left_to_fill_is_not_read(env):
    gone = events_service.create_event(env.conn, env.storage, "Gone", spotify_playlist_id=PLAYED)
    local = events_service.create_event(env.conn, env.storage, "Local")  # as a disconnect leaves it
    for event, track_id, status in ((gone, "g", "removed_upstream"), (local, "l", "matched")):
        added = events_service.add_track(env.conn, event, spotify_track_id=track_id, origin="playlist",
                                         resolver=lambda i: {"title": i, "artist": "Artist"})
        env.conn.execute("UPDATE event_tracks SET status = ? WHERE id = ?", (status, added["id"]))
    api.fill_covers(env.deps)
    assert env.deps.spotify_client.asked == ["/tracks?ids=g,l"]


def test_the_fill_leaves_room_for_the_user_and_starts_anywhere(env, monkeypatch):
    waits = []
    env.deps.stopping = SimpleNamespace(wait=waits.append, is_set=lambda: False)
    monkeypatch.setattr(api, "COVERS_PAUSE", 1.0)
    monkeypatch.setattr(api.random, "shuffle", list.reverse)
    ids = stream(env.conn, 203)[::-1]
    api.fill_covers(env.deps)
    assert env.deps.spotify_client.asked == [batch(ids[:100]), batch(ids[100:200]), batch(ids[200:])]
    assert waits == [1.0] * 3  # one before each request


def test_a_run_cut_short_goes_on_after_a_sync(env):
    source = repos.add_source(env.conn, FOLLOWED)
    ids = stream(env.conn, 1)
    client = env.deps.spotify_client
    client.errors = {ids[0]: TimeoutError()}
    api.start_filling_covers(env.deps)
    settle()
    assert covers(env.conn, "plays") == {ids[0]: None}
    client.errors = {}
    for path in ("sources/sync", f"sources/{source['id']}/sync"):
        env.conn.execute("UPDATE plays SET cover_url = NULL")
        assert env.client.post(f"/api/{path}").status_code == 200
        settle()
        assert covers(env.conn, "plays") == {ids[0]: art(ids[0])}
        env.deps.covers_cut_short = True
    # nothing was cut short: a sync starts nothing
    env.deps.covers_cut_short = False
    client.asked.clear()
    env.conn.execute("UPDATE plays SET cover_url = NULL")
    assert env.client.post(f"/api/sources/{source['id']}/sync").status_code == 200
    settle()
    assert f"/tracks/{ids[0]}" not in client.asked


def test_a_failed_import_starts_the_covers_again(env, tmp_path, monkeypatch):
    played(env.conn, "1", spotify_track_id="streamed")
    exported = tmp_path / "all.db"
    appdb.export_data(env.conn, exported)
    monkeypatch.setattr(appdb, "publish_import", Mock(side_effect=OSError("disk")))
    assert env.client.post("/api/data/import", json=inspected_import(env.client, exported)).status_code == 500
    settle()
    assert covers(env.deps.conn, "plays") == {"streamed": art("streamed")}
    env.deps.conn.close()


def test_quitting_ends_the_covers_before_the_database_closes(env, monkeypatch):
    """Closing a connection another thread uses can crash the engine."""
    ids = stream(env.conn, 201)
    monkeypatch.setattr(api, "COVERS_PAUSE", 0.3)
    client, answer = env.deps.spotify_client, env.deps.spotify_client.get
    first = threading.Event()

    def get(path, **_):
        first.set()
        return answer(path)

    async def serve(*_, **__):
        assert first.wait(5)
        monkeypatch.setattr(api, "COVERS_PAUSE", 60)

    client.get = get
    env.app.state.secrets, env.deps.oauth_listener = Mock(), Mock()
    monkeypatch.setattr(__main__.server, "serve", serve)
    assert __main__._serve(env.app, Mock()) == 0
    settle()
    assert client.asked == [batch(ids[:100])]
    env.app.state.secrets.close.assert_called_once_with()
    with pytest.raises(sqlite3.ProgrammingError):
        env.conn.execute("SELECT 1")


def test_the_history_does_not_read_every_track_for_each_play(env):
    statements = []
    env.conn.set_trace_callback(statements.append)
    performances.performance_tracks(env.conn, 1)
    env.conn.set_trace_callback(None)
    [query] = [s for s in statements if "FROM plays" in s]
    plan = [row["detail"] for row in env.conn.execute(f"EXPLAIN QUERY PLAN {query}")]
    assert not [step for step in plan if step.startswith("SCAN")], plan
