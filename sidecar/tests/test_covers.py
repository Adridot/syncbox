"""The artwork of a track is the one of its own album, wherever it is shown."""

from types import SimpleNamespace

import pytest
from test_api import make_env
from test_library_service import item, playlist_payload

from syncbox import api, events_service, library_service, performances, repos
from syncbox.spotify import SpotifyApiError

FOLLOWED, PLAYED, PRIVATE = "A" * 22, "B" * 22, "C" * 22


def art(name):
    return f"https://i.scdn.co/image/{name}"


def with_art(track_id):
    entry = item(track_id, f"Song {track_id}", "Artist")
    entry["item"]["album"] = {"images": [{"url": art("wide")}, {"url": art(track_id)}]}
    return entry


class Catalogue:
    """Every track has the artwork named after it."""

    def __init__(self, **playlists):
        self.playlists, self.asked = playlists, []

    def get(self, path, **_):
        self.asked.append(path)
        kind, wanted = path.strip("/").split("/")
        if kind == "tracks":
            return with_art(wanted)["item"]
        if wanted not in self.playlists:
            raise SpotifyApiError(404, "Spotify resource not found")
        return playlist_payload([with_art(i) for i in self.playlists[wanted]])


@pytest.fixture
def env(tmp_path):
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


def test_an_address_from_elsewhere_is_never_given_to_the_interface(env):
    source = repos.add_source(env.conn, FOLLOWED)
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
    assert covers(env.conn, "library_tracks") == {"p1": None, "t1": art("t1"), "t2": art("t2")}
    assert covers(env.conn, "event_tracks") == {"e1": art("e1"), "linked": art("linked")}  # not "new"
    assert covers(env.conn, "plays") == {"streamed": art("streamed")}
    assert rest() == before

    # what has its artwork is not asked for again
    env.deps.spotify_client.asked.clear()
    api.fill_covers(env.deps)
    assert env.deps.spotify_client.asked == [f"/playlists/{PRIVATE}"]


def test_nothing_is_asked_without_a_session(env):
    repos.add_source(env.conn, FOLLOWED)
    repos.replace_source_tracks(env.conn, 1, [track("t1")])
    env.deps.spotify_auth.connected = lambda: False
    api.fill_covers(env.deps)
    assert env.deps.spotify_client.asked == []


def test_a_played_file_shows_the_artwork_of_the_track_it_is_linked_to(env):
    repos.add_source(env.conn, FOLLOWED)
    repos.replace_source_tracks(env.conn, 1, [
        track("t1", content_id="10", cover_url=art("t1")),
        track("t2", "conflict", content_id="20", cover_url=art("t2")),  # only a guess
    ])
    played(env.conn, "1", content_id="10")
    played(env.conn, "2", content_id="20")
    played(env.conn, "3", content_id="30")
    performances.rebuild(env.conn)
    assert [t["cover_url"] for t in performances.live_status(env.conn)["tracks"]] == [art("t1"), None, None]
