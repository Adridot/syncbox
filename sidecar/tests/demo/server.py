"""Run the real engine on three made-up nights, away from any real data.

    uv run --locked python tests/demo/server.py [--reset] [--no-downloads]
                                                [--stop-before-commit | --stop-after-commit]
                                                [--live]

then `pnpm --dir ui dev` and http://localhost:5173. The databases live in a
temporary folder of their own and the "Rekordbox database" is a plain SQLite
file made from nights.json: nothing here can reach a real Rekordbox, Spotify or
the settings of an installed Syncbox. Sending an event really writes to it.

The two --stop options kill the engine on either side of that write, once. Start
it again without the option (nor --reset) to see how the interruption is
settled. To see one that cannot be: --stop-after-commit, send Mirage, then move
the file of the version sent (music/collection/mirage-long.wav for the Extended
Mix) away before starting again. The real Rekordbox has to be closed: the demo
looks for it, and never opens its data.

Links, downloads and the Deezer search are played by this file, without any
network: paste the addresses of LINKS. A download takes a few seconds and writes a silent file;
Ondes fails the first time. --no-downloads leaves the add-on out.

Studio 17 follows a made-up Spotify playlist: read again, it lost two tracks,
renamed one and gained two; the next time, one of the lost is back. Its tracks
are in the collection, one owned before, one tagged "Favoris" as well, one that
Club Atlas is about to send. What is deleted goes to the trash folder next to
the databases, never to the one of the Mac.

The library follows 17 made-up playlists. Disco Club has 11 tracks to tag. R&B
Club gives the tag "Problème" to 41 tracks that carry "R&B": a wrong setting.
Soul Club cannot be read the first time.

Three backups are there from the start: the one of December 20 is good and holds
three tracks less, the one of December 12 was damaged since, and the one of July
1 comes from a Syncbox that kept no proof of its contents.

The history holds six sets. The one of 18 tracks of December 18 plays its first
track twice, one that left the collection and one streamed from Spotify. --live
adds a set in progress, that gains a track every 20 seconds.

The collection has something for each of its checks. The first duplicates,
"Minuit Cargo", can be merged: one copy has the cue points, the other is twice
in the playlist Club. Both copies of "Verre fumé" have cue points: refused. One
file is gone, another is on a drive named DEMO-TOUR that is not plugged in, and
three names need cleaning.
"""

import asyncio
import contextlib
import json
import os
import random
import shutil
import sqlite3
import sys
import tempfile
import threading
import time
import wave
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

sys.path[:0] = [  # run as a script, outside pytest
    str(Path(__file__).parents[2] / "src"), str(Path(__file__).parents[1])
]

import syncbox  # noqa: E402, F401 - before pyrekordbox
from pyrekordbox.masterdb import models as tables  # noqa: E402
from pyrekordbox.masterdb.registry import RekordboxAgentRegistry  # noqa: E402
from sqlalchemy import event  # noqa: E402
from test_synthetic_collection import _CollectionSession, _create_schema, _engine  # noqa: E402

from syncbox import (  # noqa: E402
    acquisition, api, appdb, event_delete, event_remove, events_service, performances, rb_write,
    repos, server,
)
from syncbox.music_links import LinkError, parse_link  # noqa: E402
from syncbox.safety import backup  # noqa: E402
from syncbox.spotify import SpotifyApiError  # noqa: E402

NIGHTS = json.loads((Path(__file__).parent / "nights.json").read_text(encoding="utf-8"))
HOME = Path(tempfile.gettempdir()) / "syncbox-demo"

LINKS = {
    "https://www.deezer.com/track/1001": [("1001", "Riviera", "Lumen", 479)],
    "https://www.deezer.com/track/1002": [("1002", "Ondes", "Ilo & Sato", 175)],
    "https://www.deezer.com/album/100": [
        ("1001", "Riviera", "Lumen", 479),
        ("1002", "Ondes", "Ilo & Sato", 175),
        ("1003", "Contre-jour", "Lumen", 254),
    ],
}
DOWNLOAD_SECONDS = 4


def resolve_link(url, **_):
    source = parse_link(url)
    if source["url"] not in LINKS:
        raise LinkError("provider_item_unavailable")
    return {
        **source, "title": "Demo",
        "entries": [
            {"item_id": item, "url": f"https://www.deezer.com/track/{item}", "available": True,
             "title": title, "artist": artist, "duration_seconds": seconds}
            for item, title, artist, seconds in LINKS[source["url"]]
        ],
    }


def search(query, limit=15):
    """The Deezer catalogue, as far as LINKS goes."""
    words = query.casefold().split()
    return [
        {"id": int(item), "title": title, "artist": artist, "album": "Demo", "duration": seconds,
         "preview_url": None, "cover_url": None}
        for item, title, artist, seconds in LINKS["https://www.deezer.com/album/100"]
        if any(word in f"{title} {artist}".casefold() for word in words)
    ][:limit]


def silent_file(output: Path) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(output), "wb") as audio:
        audio.setparams((1, 2, 44100, 0, "NONE", ""))
        audio.writeframes(bytes(88200))


class Downloads:
    """A silent file after a few seconds; Ondes needs a second attempt."""

    def __init__(self):
        self.failed = False

    def __call__(self, data_dir, arl, isrc, work_dir, *, track_id=None, exact_item=False, cancelled=None):
        time.sleep(DOWNLOAD_SECONDS)
        if track_id == 1002 and not self.failed:
            self.failed = True
            raise ConnectionError("provider_unreachable")
        output = Path(work_dir) / f"{track_id or isrc}.wav"
        silent_file(output)
        return {"output_path": str(output), "effective_deezer_track_id": track_id, "quality": 1}


class Collection:
    """What rb.SnapshotCache answers, from a list of rows."""

    current_fingerprint = (("demo", 1),)

    def get(self, storage_root):
        return [
            {
                "remixer": None, "isrc": None, "resolved_path": None,
                "file_missing": False, "ownership": "external", "tags": [],
                "file_path": f"/demo/{row['content_id']}.flac", **row,
            }
            for row in NIGHTS["collection"]
        ]

    def invalidate(self):
        pass


class Ids:
    def __next__(self):
        return random.randrange(10**6, 10**9)  # still unused after a restart


def count_updates(db, *_) -> None:
    """The update sequence pyrekordbox keeps: a merge is checked against it."""
    sequence = db.get(tables.AgentRegistry, "localUpdateCount")
    for row in db.new | db.dirty:
        if row is not sequence and hasattr(row, "rb_local_usn"):
            sequence.int_1 += 1
            row.rb_local_usn = sequence.int_1


def write_collection(path: Path, storage: Path) -> None:
    """The collection of nights.json, as a database Syncbox can write to."""
    _create_schema(_engine(path))
    with contextlib.closing(sqlite3.connect(path)) as db, db:
        db.execute("INSERT INTO agentRegistry (registry_id, int_1) VALUES ('localUpdateCount', 1)")
    with _CollectionSession(_engine(path), info={"ids": Ids()}) as db:
        for row in NIGHTS["collection"]:
            audio = storage / "collection" / f"{row['content_id']}.wav"
            silent_file(audio)
            db.add(tables.DjmdContent.create(
                ID=row["content_id"], UUID=row["content_id"], Title=row["title"],
                ArtistID=rb_write.find_or_create_artist(db, row["artist"]).ID,
                Length=row["duration_ms"] // 1000, BitRate=row["bit_rate"],
                Analysed=row.get("analysed"), FolderPath=str(audio), **rb_write.NEW_ROW_STATUS,
            ))
        db.commit()


def use_collection(path: Path, *, stop: str | None = None, patch=setattr) -> None:
    """Every read and write of Rekordbox goes to ``path``, and only there."""
    def check(asked):
        if Path(asked).resolve() != path.resolve():
            raise AssertionError("the demo opens its own collection only")

    def read(asked):
        # a backup is read from a temporary copy, where no real collection is
        if not Path(asked).resolve().is_relative_to(Path(tempfile.gettempdir()).resolve()):
            check(asked)
        return sqlite3.connect(f"{Path(asked).resolve().as_uri()}?mode=ro", uri=True)

    def write(asked, **_):
        check(asked)
        engine = _engine(path)
        session = _CollectionSession(engine, info={"ids": Ids()})
        event.listen(session, "before_flush", count_updates)
        if stop == "before":
            event.listen(engine, "commit", lambda connection: os._exit(73))
        elif stop == "after":
            event.listen(session, "after_commit", lambda session: os._exit(73))
        return session

    for name, module in list(sys.modules.items()):
        if name.startswith("syncbox."):
            for opener, own in (("open_readonly", read), ("open_rekordbox", write)):
                if hasattr(module, opener):
                    patch(module, opener, own)
    # the plain session has no pyrekordbox commit to drain this buffer
    RekordboxAgentRegistry.disable_tracking()


def seed(conn, storage: Path) -> None:
    """The nights as the engine would store them. Their dates are fixed, so
    that a place remembered by the interface is found again after a restart."""
    for night in NIGHTS["events"]:
        folder = storage / "_syncbox" / "events" / night["name"].lower().replace(" ", "-")
        (folder / "audio").mkdir(parents=True, exist_ok=True)
        event_id = conn.execute(
            "INSERT INTO events (name, slug, default_tag, spotify_playlist_id, staging_dir,"
            " status, applied_at, created_at, held_on, pinned)"
            " VALUES (?, ?, ?, ?, ?, ?, '2026-12-20 18:00:00', '2026-12-01 10:00:00', ?, ?)",
            (night["name"], folder.name, night["name"], f"manual:{folder.name}", str(folder),
             night["status"], night["held_on"], night["pinned"]),
        ).lastrowid
        conn.executemany(
            "INSERT INTO event_tracks (event_id, title, artist, duration_ms, status, origin)"
            " VALUES (?, ?, ?, ?, ?, 'manual')",
            [(event_id, *track) for track in night["tracks"]],
        )


STUDIO, ATLAS = "Studio 17", "Club Atlas"


# name, its Rekordbox tag, tracks, how many of them wait for it, tag they all carry
PLAYLISTS = [
    ("Disco Club", "Disco Club", 30, 11, "House"),
    ("R&B Club", "Problème", 43, 41, "R&B"),
    ("Soul Club", "Soul", 6, 0, None),
    *((name, name, 5, 0, None) for name in (
        "Deep House", "Balearic", "Ambient", "Italo Disco", "Tech House", "Warm Up", "Nu Disco",
        "Late Night", "UK Garage", "French Touch", "Downtempo", "Funk", "Closing", "Archives")),
]


def playlist_id(number: int) -> str:
    return f"demoplaylist{number:010}"


class Spotify:
    """The playlist of Studio 17, that changes between two readings, and the
    followed ones, that never do."""

    def __init__(self):
        self.readings = 0
        self.soul_refused = False
        self.tracks = next(e for e in NIGHTS["events"] if e["name"] == STUDIO)["tracks"]

    def get(self, path):
        if "demoplaylist" in path:
            number = int(path[-10:])
            if number == 2 and not self.soul_refused:
                self.soul_refused = True
                raise SpotifyApiError(503, "Service temporarily unavailable")
            return {"snapshot_id": "demo", "name": PLAYLISTS[number][0]}
        self.readings += 1
        lost = {"studio-5", "studio-7"} if self.readings == 1 else {"studio-7"}
        rows = [(f"studio-{n}", *track[:3]) for n, track in enumerate(self.tracks)]
        rows += [("studio-new-1", "Riviera", "Lumen", 479000), ("studio-new-2", "Contre-jour", "Lumen", 254000)]
        return {"items": {"next": None, "items": [
            {"item": {
                "id": item, "type": "track", "artists": [{"name": artist}], "duration_ms": duration,
                "name": f"{title} (2026 Remaster)" if item == "studio-6" else title, "external_ids": {},
            }}
            for item, title, artist, duration in rows if item not in lost
        ]}}


def play_studio(deps, collection: Path) -> None:
    """Studio 17 as it is after a real send: entries, files, tag and playlist."""
    night = dict(deps.conn.execute("SELECT * FROM events WHERE name = ?", (STUDIO,)).fetchone())
    if not night["spotify_playlist_id"].startswith("manual:"):
        return
    deps.conn.execute(
        "UPDATE events SET spotify_playlist_id = ? WHERE id = ?", ("studio17" + "0" * 14, night["id"]))
    with _CollectionSession(_engine(collection), info={"ids": Ids()}) as db:
        tag = rb_write.find_or_create_mytag(db, STUDIO, events_service.SITUATION_CATEGORY)
        other = rb_write.find_or_create_mytag(db, "Favoris", "Genre")
        folder = rb_write.ensure_playlist_folder(db, events_service.EVENT_FOLDER_NAME)
        rb_write.create_or_repair_smart_playlist(db, STUDIO, folder.ID, tag.ID)
        for n, track in enumerate(events_service.list_event_tracks(deps.conn, night["id"])):
            item = f"studio-{n}"
            audio = None
            if track["status"] == "applied":
                name = f"{track['artist']} - {track['title']}.wav"
                audio = (Path(deps.storage_root) / "collection" if n == 1
                         else Path(night["staging_dir"]) / "audio") / name
                silent_file(audio)
                db.add(tables.DjmdContent.create(
                    ID=item, UUID=item, Title=track["title"],
                    ArtistID=rb_write.find_or_create_artist(db, track["artist"]).ID,
                    Length=track["duration_ms"] // 1000, FolderPath=str(audio), **rb_write.NEW_ROW_STATUS,
                ))
                rb_write.tag_content(db, item, tag.ID)
                if n == 2:
                    rb_write.tag_content(db, item, other.ID)
            deps.conn.execute(
                "UPDATE event_tracks SET spotify_track_id = ?, origin = 'playlist', content_id = ?,"
                " staging_file_path = ? WHERE id = ?",
                (item, audio and item, str(audio) if audio and n != 1 else None, track["id"]))
            if n == 4:
                deps.conn.execute(
                    "INSERT INTO event_tracks (event_id, title, artist, duration_ms, status, origin,"
                    " content_id, chosen_content_id, confidence)"
                    " SELECT id, ?, ?, ?, 'matched', 'manual', ?, ?, 100 FROM events WHERE name = ?",
                    (track["title"], track["artist"], track["duration_ms"], item, item, ATLAS))
        db.commit()


def follow_playlists(deps, collection: Path) -> None:
    """The library as it is after a first reading of its playlists."""
    if repos.list_sources(deps.conn):
        return
    names = [track[:3] for night in NIGHTS["events"] for track in night["tracks"]]
    with _CollectionSession(_engine(collection), info={"ids": Ids()}) as db:
        for number, (name, tag, size, waiting, shared) in enumerate(PLAYLISTS):
            # each keeps its own category: only "Problème" is not about music
            own = rb_write.find_or_create_mytag(db, tag, "À trier" if tag == "Problème" else "Genre")
            other = shared and rb_write.find_or_create_mytag(db, shared, "Genre")
            rows = []
            for n in range(size):
                item = f"library-{number}-{n}"
                title, artist, duration = names[(number * 7 + n) % 41]
                audio = Path(deps.storage_root) / "collection" / f"{item}.wav"
                silent_file(audio)
                db.add(tables.DjmdContent.create(
                    ID=item, UUID=item, Title=title, ArtistID=rb_write.find_or_create_artist(db, artist).ID,
                    Length=duration // 1000, FolderPath=str(audio), **rb_write.NEW_ROW_STATUS,
                ))
                if n >= waiting:
                    rb_write.tag_content(db, item, own.ID)
                if other:
                    rb_write.tag_content(db, item, other.ID)
                rows.append({
                    "spotify_track_id": item, "title": title, "artist": artist, "duration_ms": duration,
                    "status": "matched" if n < waiting else "imported", "content_id": item,
                    "match_method": "isrc", "confidence": 100, "tags": [tag],
                })
            if name == "Late Night":
                rows += [
                    {"spotify_track_id": "library-lost", "title": "Contre-jour", "artist": "Lumen",
                     "duration_ms": 254000, "status": "missing", "tags": [tag]},
                    {"spotify_track_id": "library-refused", "title": "Ondes", "artist": "Ilo & Sato",
                     "duration_ms": 175000, "status": "ignored", "prior_status": "missing", "tags": [tag]},
                ]
            source = repos.add_source(deps.conn, playlist_id(number), name=name, tags=[tag])
            repos.replace_source_tracks(deps.conn, source["id"], rows)
            repos.update_source(deps.conn, source["id"], snapshot_id="demo", status="synced")
            repos.record_sync_run(
                deps.conn, source["id"], "2026-12-22T09:00:00", "2026-12-22T09:00:00", "demo", {})
        db.commit()


SETS = [  # name typed by the user, start (UTC), number of tracks, seconds between two
    ("Atelier Nord", "2026-12-19 21:08:00", 46, 240),
    (None, "2026-12-18 22:17:00", 18, 240),
    (None, "2026-12-12 19:55:00", 63, 240),
    ("Disco Club", "2026-12-20 18:42:00", 6, 240),
    (None, "2026-12-08 14:00:00", 4, 240),
    (None, "2026-12-14 10:00:00", 30, 0),  # copied from a USB stick
]


def played(collection: Path, session: str, position: int, content: str, at: datetime) -> None:
    with contextlib.closing(sqlite3.connect(collection)) as db, db:
        db.execute("INSERT OR IGNORE INTO djmdHistory (ID, Name, Attribute, rb_local_deleted)"
                   " VALUES (?, ?, 0, 0)", (session, f"HISTORY {session}"))
        db.execute(
            "INSERT INTO djmdSongHistory (ID, UUID, HistoryID, ContentID, TrackNo, created_at,"
            " rb_local_deleted) VALUES (?, ?, ?, ?, ?, ?, 0)",
            (f"{session}-{position}", f"{session}-{position}", session, content, position,
             f"{at:%Y-%m-%d %H:%M:%S}.000 +00:00"))


def play_sets(deps, collection: Path) -> None:
    """A history to rebuild: call it once use_collection leads to this file."""
    tracks = next(e for e in NIGHTS["events"] if e["name"] == "Maud & Léo")["tracks"][:30]
    with _CollectionSession(_engine(collection), info={"ids": Ids()}) as db:
        if db.query(tables.DjmdContent).filter_by(ID="played-0").count():
            return
        for n, (title, artist, duration, _) in enumerate(tracks):
            audio = Path(deps.storage_root) / "collection" / f"{artist} - {title}.wav"
            silent_file(audio)
            gone = {"rb_local_deleted": 1} if n in (4, 7) else {}
            db.add(tables.DjmdContent.create(
                ID=f"played-{n}", UUID=f"played-{n}", Title=title,
                ArtistID=rb_write.find_or_create_artist(db, artist).ID, Length=duration // 1000,
                FolderPath="spotify:track:" + "7" * 22 if n == 7 else str(audio),
                **{**rb_write.NEW_ROW_STATUS, **gone},
            ))
        db.commit()
    for number, (_, start, size, gap) in enumerate(SETS):
        for n in range(size):
            content = 0 if (number, n) == (1, 11) else n % len(tracks)
            if number != 1 and content in (4, 7):
                content += 20
            played(collection, f"set-{number}", n + 1, f"played-{content}",
                   datetime.fromisoformat(start) + timedelta(seconds=n * gap))
    performances.refresh(deps.conn, str(collection), resolve_metadata=False)
    for number, (name, *_) in enumerate(SETS):
        deps.conn.execute(
            "UPDATE performances SET name = ? WHERE anchor_uuid = ?", (name, f"set-{number}-1"))


CHECKS = [  # id, title, artist, ISRC, cue points, tag, positions in the playlist Club, file
    ("cargo-a", "Minuit Cargo", "Sélène", "FRDEM2600001", 2, "House", [2], "here"),
    ("cargo-b", "Minuit Cargo", "Sélène", "FRDEM2600001", 0, "Favoris", [3, 8], "here"),
    ("verre-a", "Verre fumé", "Sélène", "FRDEM2600002", 1, "House", [5], "here"),
    ("verre-b", "Verre fumé", "Sélène", "FRDEM2600002", 1, None, [], "here"),
    ("perdu", "Perdu en mer", "Oriel", None, 0, "House", [6], "gone"),
    ("loin", "Loin du port", "Oriel", None, 3, "House", [7], "/Volumes/DEMO-TOUR/Loin du port.wav"),
    ("names-1", "Grand large (feat. Ondine)", "Oriel", None, 0, "House", [], "here"),
    ("names-2", "Sel &amp; Fer", "Oriel", None, 0, "House", [], "here"),
    ("names-3", "Bitume [www.example.com]", "Oriel", None, 0, None, [], "here"),
]


def play_checks(deps, collection: Path) -> None:
    """Something for each check of the Collection screen."""
    with _CollectionSession(_engine(collection), info={"ids": Ids()}) as db:
        if db.query(tables.DjmdPlaylist).filter_by(ID="club").count():
            return
        db.add(tables.DjmdPlaylist.create(
            ID="club", UUID="club", Name="Club", Attribute=0, ParentID="root", Seq=1,
            **rb_write.NEW_ROW_STATUS))
        places = {1: "library-0-0", 4: "library-0-1"}
        for item, title, artist, isrc, cues, tag, positions, file in CHECKS:
            audio = Path(deps.storage_root) / "collection" / f"{item}.wav"
            if file == "here":
                silent_file(audio)
            db.add(tables.DjmdContent.create(
                ID=item, UUID=item, Title=title, ISRC=isrc, Length=312, BitRate=1411,
                ArtistID=rb_write.find_or_create_artist(db, artist).ID,
                FolderPath=file if file.startswith("/") else str(audio), **rb_write.NEW_ROW_STATUS))
            if tag:
                rb_write.tag_content(db, item, rb_write.find_or_create_mytag(db, tag, "Genre").ID)
            for n in range(cues):
                db.add(tables.DjmdCue.create(
                    ID=f"{item}-{n}", UUID=f"{item}-{n}", ContentID=item, InMsec=n * 1000,
                    **rb_write.NEW_ROW_STATUS))
            places.update(dict.fromkeys(positions, item))
        for position, item in places.items():
            db.add(tables.DjmdSongPlaylist.create(
                ID=f"club-{position}", UUID=f"club-{position}", PlaylistID="club", ContentID=item,
                TrackNo=position, **rb_write.NEW_ROW_STATUS))
        db.commit()


def play_backups(deps, collection: Path) -> None:
    """One backup of each kind: good, damaged since, and from a Syncbox that
    kept no proof. The good one is older than three tracks."""
    if deps.backups_root.exists():
        return
    with contextlib.closing(sqlite3.connect(collection)) as db, db:
        db.execute("UPDATE djmdContent SET rb_local_deleted = 1 WHERE ID LIKE 'names-%'")
    names = {"20261220-184200": "event_apply", "20261212-201500": "library_apply", "20260701-090000": None}
    for stamp, reason in names.items():
        made = backup.create_backup(
            collection, deps.backups_root, retention=0, app_db_path=deps.app_db_path, reason=reason or "")
        folder = made.rename(made.with_name(f"rekordbox-db-{stamp}"))
        if stamp.startswith("20261212"):
            with (folder / collection.name).open("r+b") as damaged:
                damaged.seek(-7, os.SEEK_END)  # same size: only a full reading finds it
                damaged.write(b"damaged")
        if reason is None:
            (folder / "manifest.json").unlink()
            shutil.rmtree(folder / "syncbox")
    with contextlib.closing(sqlite3.connect(collection)) as db, db:
        db.execute("UPDATE djmdContent SET rb_local_deleted = 0 WHERE ID LIKE 'names-%'")


def keep_playing(collection: Path) -> None:
    session, now = f"live-{time.time():.0f}", datetime.now(timezone.utc)
    for n in range(100_000):
        played(collection, session, n + 1, f"played-{8 + n % 20}",
               now - timedelta(minutes=2 * (12 - n)) if n < 12 else datetime.now(timezone.utc))
        if n >= 12:
            time.sleep(20)


def to_demo_trash(path, *, consent_to_permanent_delete=False):
    trash = HOME / "trash"
    trash.mkdir(exist_ok=True)
    os.replace(path, trash / Path(path).name)
    return "trashed"


def deps_in(home: Path, *, downloads: bool = False, writable: bool = False) -> api.Deps:
    storage = home / "music"
    storage.mkdir(parents=True, exist_ok=True)
    collection = home / ("collection.db" if writable else "not-a-rekordbox-database.txt")
    if not writable:
        collection.write_text("demo\n")
    elif not collection.exists():
        write_collection(collection, storage)
    conn = appdb.open_app_db(home / "syncbox.db")
    if not conn.execute("SELECT 1 FROM events").fetchone():
        seed(conn, storage)
    deps = api.Deps(
        conn, cache=None if writable else Collection(), app_db_path=home / "syncbox.db", link_resolver=resolve_link,
        acquisition_runner=Downloads(), secrets=SimpleNamespace(get=lambda name: "demo"),
    )
    deps.settings.update({
        "rekordbox_db_path": str(collection), "storage_root": str(storage),
        "deezer_acquisition_enabled": downloads,
    })
    return deps


if __name__ == "__main__":
    with contextlib.closing(server.bind_api_socket()) as sock:
        if "--reset" in sys.argv:
            shutil.rmtree(HOME, ignore_errors=True)
        print(f"Demo nights in {HOME}, on http://{server.HOST}:{server.PORT}")
        downloads = "--no-downloads" not in sys.argv
        acquisition.deezer_search = search
        if downloads:
            acquisition.component_status = lambda data_dir: {
                "installed": True, "capabilities": ["exact_deezer_item"],
            }
        deps = deps_in(HOME, downloads=downloads, writable=True)
        play_studio(deps, HOME / "collection.db")
        follow_playlists(deps, HOME / "collection.db")
        deps.spotify_client = Spotify()
        for module in (event_delete, event_remove, events_service):
            module.delete_file = to_demo_trash
        use_collection(HOME / "collection.db", stop=next(
            (side for side in ("before", "after") if f"--stop-{side}-commit" in sys.argv), None))
        play_sets(deps, HOME / "collection.db")
        play_checks(deps, HOME / "collection.db")
        play_backups(deps, HOME / "collection.db")
        if "--live" in sys.argv:
            threading.Thread(target=keep_playing, args=(HOME / "collection.db",), daemon=True).start()
        api.recover_links(deps)  # as __main__._serve does, before the workers
        api.LinkImportWorker(deps).start()
        api.AcquisitionWorker(deps).start()
        asyncio.run(server.serve(api.build_app(deps), sockets=[sock]))
