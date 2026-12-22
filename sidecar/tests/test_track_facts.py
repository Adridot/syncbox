"""What the interface shows apart from each other (0018): the file, its
analysis, the tag in Rekordbox, the artwork, the queue and the files left over."""

import json

import pytest
from test_api import make_env, rb_row

from syncbox import events_service, link_imports, link_resolution, provider_http
from syncbox.library_service import _spotify_track

COVER = "https://i.scdn.co/image/ab67616d00004851"


def gig(env, **track):
    event = env.client.post("/api/events", json={"name": "Gig"}).json()
    row = events_service.add_track(env.conn, event, title="Mirage", artist="Nora Venn")
    change(env, row["id"], **track)
    return event, f"/api/events/{event['id']}/tracks/{row['id']}"


def change(env, track_id, **values):
    for key, value in values.items():
        env.conn.execute(f"UPDATE event_tracks SET {key} = ? WHERE id = ?", (value, track_id))


@pytest.mark.parametrize(("raw", "said"), [(None, None), (0, False), (105, True)])
def test_an_applied_track_says_file_analysis_and_tag_apart(tmp_path, raw, said):
    audio = tmp_path / "mirage.mp3"
    audio.write_bytes(b"audio")
    row = rb_row("7", file_path=str(audio), analysed=raw, tags=["Gig"])
    env = make_env(tmp_path, rows=[row])
    _, path = gig(env, status="applied", content_id="7")
    facts = env.client.get(f"{path}/facts").json()
    assert (facts["file"], facts["analysed"], facts["tagged"]) == (True, said, True)
    assert facts["entry"] is True
    assert facts["version"]["title"] == "Track 7"

    # the drive goes, the tag is taken off in Rekordbox: nothing is remembered
    audio.unlink()
    row["tags"] = []
    facts = env.client.get(f"{path}/facts").json()
    assert (facts["file"], facts["tagged"]) == (False, False)


def test_what_cannot_be_checked_is_unknown_not_refused(tmp_path):
    env = make_env(tmp_path)
    _, path = gig(env, status="applied", content_id="7")
    # gone from Rekordbox: that is known, and not a tag taken off
    assert env.client.get(f"{path}/facts").json() == {
        "file": None, "entry": False, "analysed": None, "tagged": None, "version": None,
    }
    env.cache.get = lambda root: 1 / 0
    response = env.client.get(f"{path}/facts")
    assert response.status_code == 200
    assert set(response.json().values()) == {None}


def test_a_track_that_left_the_playlist_is_still_checked(tmp_path):
    env = make_env(tmp_path, rows=[rb_row("7", analysed=1, tags=["Gig"])])
    _, path = gig(env, status="removed_upstream", prior_status="applied", content_id="7")
    facts = env.client.get(f"{path}/facts").json()
    assert (facts["entry"], facts["analysed"], facts["tagged"]) == (True, True, True)


def test_a_downloaded_file_is_there_or_not(tmp_path):
    env = make_env(tmp_path)
    audio = tmp_path / "a.wav"
    audio.write_bytes(b"audio")
    _, path = gig(env, status="ready", staging_file_path=str(audio))
    assert env.client.get(f"{path}/facts").json()["file"] is True
    audio.unlink()
    assert env.client.get(f"{path}/facts").json()["file"] is False


def test_only_a_catalogue_image_is_kept():
    assert provider_http.artwork_url(COVER) == COVER
    for refused in (
        None, 3, "", "http://i.scdn.co/a", "https://evil.example/a", "https://scdn.co.evil.example/a",
        "https://user:x@i.scdn.co/a", "https://i.scdn.co:8443/a", "https://[", "file:///etc/passwd",
        COVER + "a" * 500, "https://evil.example\\.scdn.co/a",
    ):
        assert provider_http.artwork_url(refused) is None


def test_an_address_from_an_imported_database_is_checked_again(tmp_path):
    env = make_env(tmp_path)
    event, path = gig(env, cover_url="https://tracker.example/p.png")
    shown = lambda: env.client.get(f"/api/events/{event['id']}").json()["tracks"][0]["cover_url"]  # noqa: E731
    assert shown() is None
    change(env, int(path.rsplit("/", 1)[1]), cover_url=COVER)
    assert shown() == COVER


def test_a_link_to_a_deezer_album_brings_its_cover_into_the_event(tmp_path, monkeypatch):
    cover = "https://cdn-images.dzcdn.net/images/cover/a/56x56.jpg"
    # only the album has it, its tracks come without
    track = {"id": 1001, "title": "Riviera", "artist": {"name": "Lumen"}, "duration": 479}
    monkeypatch.setattr(provider_http, "request", lambda url, **_: (200, {}, json.dumps(
        {"data": [track], "total": 1} if "/tracks" in url else {"title": "LP", "cover_small": cover}
    ), url))
    env = make_env(tmp_path)
    event = env.client.post("/api/events", json={"name": "Gig"}).json()
    url = "https://www.deezer.com/album/100"
    started = link_imports.start(env.conn, event["id"], url, "token-cover")
    link_imports.claim(env.conn, "test")
    link_imports.finish(env.conn, started["id"], "test", manifest=link_resolution.resolve(url))
    root = f"/api/events/{event['id']}"
    (entry,) = env.client.get(f"{root}/link-imports/{started['id']}").json()["manifest"]["entries"]
    env.client.post(f"{root}/link-imports/{started['id']}/commit",
                    json={"selected_keys": [entry["entry_key"]], "readd_keys": []})
    assert [track["cover_url"] for track in env.client.get(root).json()["tracks"]] == [cover]


def test_artwork_follows_the_track_from_the_catalogue_to_the_event(tmp_path):
    images = [{"url": "https://i.scdn.co/image/640"}, {"url": COVER}]
    item = {"id": "4cOdK2wGLETKBW3PvgPWqT", "name": "Mirage", "artists": [{"name": "Nora"}]}
    meta = _spotify_track({"track": {**item, "album": {"images": images}}})
    assert meta["cover_url"] == COVER  # the smallest one

    # an album gives its own cover to its tracks
    class Client:
        def get(self, path):
            return {"name": "LP", "images": images, "tracks": {"items": [item], "total": 1}}

    manifest = link_resolution.resolve(
        "https://open.spotify.com/album/4aawyAB9vmqN3uQ7FjRGTy", spotify_client=Client()
    )
    assert [entry["cover_url"] for entry in manifest["entries"]] == [COVER]

    env = make_env(tmp_path)
    event = env.client.post("/api/events", json={"name": "Gig"}).json()
    env.conn.execute("UPDATE events SET spotify_playlist_id = 'x' WHERE id = ?", (event["id"],))
    refresh = lambda cover: events_service.refresh_from_playlist(  # noqa: E731
        env.conn, event, [{**meta, "cover_url": cover}]
    )
    refresh(None)
    # an event made before 0018 gets its artwork without being told changed
    assert refresh(COVER) == {"added": 0, "updated": 0, "removed": 0}
    assert env.client.get(f"/api/events/{event['id']}").json()["tracks"][0]["cover_url"] == COVER
    refresh(None)  # a playlist that says nothing takes nothing away
    assert events_service.list_event_tracks(env.conn, event["id"])[0]["cover_url"] == COVER


def test_unfinished_links_come_back_in_order_whatever_was_added_since(tmp_path):
    env = make_env(tmp_path)
    event = env.client.post("/api/events", json={"name": "Gig"}).json()
    paste = lambda n: link_imports.start(  # noqa: E731
        env.conn, event["id"], f"https://www.deezer.com/track/{n}", f"token-{n:04}"
    )["id"]
    first, second = paste(1), paste(2)
    env.conn.execute("UPDATE event_link_imports SET state = 'failed'")
    for n in range(3, 60):
        env.conn.execute(
            "UPDATE event_link_imports SET state = 'committed' WHERE id = ?", (paste(n),)
        )
    listed = env.client.get(f"/api/events/{event['id']}/link-imports").json()["imports"]
    assert [row["id"] for row in listed] == [first, second]


def test_the_queue_says_which_event_and_where_its_track_stands(tmp_path):
    env = make_env(tmp_path)
    event, path = gig(env)
    track_id = int(path.rsplit("/", 1)[1])
    env.conn.execute(
        "INSERT INTO acquisition_jobs (scope, ref, status, event_id, event_track_id)"
        " VALUES ('event', ?, 'failed', ?, ?)", (str(track_id), event["id"], track_id),
    )
    change(env, track_id, status="applied")
    (job,) = env.client.get("/api/acquisition/jobs").json()["recent"]
    assert (job["event_name"], job["owner_status"], job["status"]) == ("Gig", "applied", "failed")


def test_none_of_them_can_be_taken_back_when_the_track_has_a_file(tmp_path):
    env = make_env(tmp_path, rows=[rb_row("7", title="Mirage", artist="Nora Venn")])
    event, path = gig(env)
    staged = tmp_path / "storage" / "_syncbox" / "events" / "gig" / "audio" / "mirage.mp3"
    staged.write_bytes(b"audio")
    change(env, int(path.rsplit("/", 1)[1]), status="matched", content_id="7", staging_file_path=str(staged))
    pick = lambda content_id: env.client.post(f"{path}/match", json={"content_id": content_id})  # noqa: E731

    assert pick(None).json()["status"] == "missing"
    env.client.post(f"/api/events/{event['id']}/claim")
    (track,) = env.client.get(f"/api/events/{event['id']}").json()["tracks"]
    assert (track["status"], track["chosen_content_id"]) == ("ready", "")
    assert pick("7").json()["status"] == "matched"

    # a download nobody refused a version for is not reopened that way
    change(env, track["id"], status="ready", chosen_content_id=None)
    assert pick("7").status_code == 400


def test_a_file_no_track_uses_is_named_until_the_user_cleans_up(tmp_path):
    owned = tmp_path / "storage" / "owned.mp3"
    env = make_env(tmp_path, rows=[rb_row("7", file_path=str(owned), title="Mirage (Long)")])
    owned.write_bytes(b"audio")
    event, path = gig(env)
    track_id = int(path.rsplit("/", 1)[1])
    staged = tmp_path / "storage" / "_syncbox" / "events" / "gig" / "audio" / "mirage.mp3"
    staged.write_bytes(b"audio")
    unlisted = lambda: env.client.get(f"/api/events/{event['id']}/unlisted").json()["unlisted"]  # noqa: E731
    change(env, track_id, status="ready", staging_file_path=str(staged))
    assert unlisted() == []

    # another version is chosen: the download serves nothing any more
    change(env, track_id, status="matched", content_id="7", chosen_content_id="7")
    assert unlisted() == [str(staged)]
    # written to Rekordbox, then out of the playlist: the file is no more used
    change(env, track_id, status="applied")
    assert unlisted() == [str(staged)]
    change(env, track_id, status="removed_upstream", prior_status="applied")
    assert unlisted() == [str(staged)]
    # one dropped in the folder says it under its row, until it is applied
    change(env, track_id, origin="adopted", status="matched")
    assert unlisted() == []
    change(env, track_id, status="applied")
    assert unlisted() == [str(staged)]
    # unless it is the very file the collection plays
    env.cache.rows[0]["file_path"] = str(staged)
    assert unlisted() == []
    env.cache.rows[0]["file_path"] = str(owned)
    # or nobody can tell which file the track plays
    read, env.cache.get = env.cache.get, lambda root: 1 / 0
    assert unlisted() == []
    env.cache.get = read

    # the file of the entry went away: the download is what is left to play
    owned.rename(tmp_path / "elsewhere.mp3")
    change(env, track_id, status="matched", origin="manual")
    assert unlisted() == []
    (tmp_path / "elsewhere.mp3").rename(owned)
    assert unlisted() == [str(staged)]

    change(env, track_id, status="removed", content_id=None)
    assert unlisted() == [str(staged)]
    # out of the event, and still played by Rekordbox, or by who knows what
    env.cache.rows.append(rb_row("9", file_path=str(staged)))
    assert unlisted() == []
    env.cache.rows.pop()
    env.cache.get = lambda root: 1 / 0
    assert unlisted() == []
    env.cache.get = read
    # another event plays the same recording from here
    other = env.client.post("/api/events", json={"name": "Other"}).json()
    shared = events_service.add_track(env.conn, other, title="Mirage")
    change(env, shared["id"], status="ready", staging_file_path=str(staged))
    assert unlisted() == []
    change(env, shared["id"], status="removed")
    assert unlisted() == [str(staged)]
    assert staged.exists()


def test_a_download_is_not_taken_twice_when_the_music_folder_is_behind_a_link(tmp_path):
    env = make_env(tmp_path)
    event, path = gig(env)
    folder = tmp_path / "storage" / "_syncbox" / "events" / "gig"
    audio = folder / "audio" / "1001.wav"
    audio.write_bytes(b"audio")
    link = tmp_path / "linked"
    link.symlink_to(folder)
    env.conn.execute("UPDATE events SET staging_dir = ? WHERE id = ?", (str(link), event["id"]))
    # what a download records: the real path
    change(env, int(path.rsplit("/", 1)[1]), status="ready", staging_file_path=str(audio.resolve()))
    env.conn.execute(
        "INSERT INTO event_tracks (event_id, title, status) VALUES (?, '1001', 'missing')", (event["id"],)
    )
    answer = env.client.post(f"/api/events/{event['id']}/claim").json()
    assert answer == {"claimed": []}
    assert env.client.get(f"/api/events/{event['id']}/unlisted").json() == {"unlisted": []}
