"""Run the real engine on three made-up nights, away from any real data.

    uv run --locked python tests/demo/server.py [--reset] [--no-downloads]

then `pnpm --dir ui dev` and http://localhost:5173. The databases live in a
temporary folder of their own, the collection is the short list of nights.json
and the "Rekordbox database" is a text file: nothing here can reach a real
Rekordbox, Spotify or the settings of an installed Syncbox.

Links, downloads and the Deezer search are played by this file, without any
network: paste the addresses of LINKS. A download takes a few seconds and writes a silent file;
Ondes fails the first time. --no-downloads leaves the add-on out.
"""

import asyncio
import contextlib
import json
import shutil
import sys
import tempfile
import time
import wave
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).parents[2] / "src"))  # run as a script, outside pytest

from syncbox import acquisition, api, appdb, server  # noqa: E402
from syncbox.music_links import LinkError, parse_link  # noqa: E402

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


class Downloads:
    """A silent file after a few seconds; Ondes needs a second attempt."""

    def __init__(self):
        self.failed = False

    def __call__(self, data_dir, arl, isrc, work_dir, *, track_id=None, exact_item=False):
        time.sleep(DOWNLOAD_SECONDS)
        if track_id == 1002 and not self.failed:
            self.failed = True
            raise ConnectionError("provider_unreachable")
        output = Path(work_dir) / f"{track_id or isrc}.wav"
        output.parent.mkdir(parents=True, exist_ok=True)
        with wave.open(str(output), "wb") as audio:
            audio.setparams((1, 2, 44100, 0, "NONE", ""))
            audio.writeframes(bytes(88200))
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


def deps_in(home: Path, *, downloads: bool = False) -> api.Deps:
    storage = home / "music"
    storage.mkdir(parents=True, exist_ok=True)
    collection = home / "not-a-rekordbox-database.txt"
    collection.write_text("demo\n")
    conn = appdb.open_app_db(home / "syncbox.db")
    if not conn.execute("SELECT 1 FROM events").fetchone():
        seed(conn, storage)
    deps = api.Deps(
        conn, cache=Collection(), app_db_path=home / "syncbox.db", link_resolver=resolve_link,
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
        deps = deps_in(HOME, downloads=downloads)
        api.LinkImportWorker(deps).start()
        api.AcquisitionWorker(deps).start()
        asyncio.run(server.serve(api.build_app(deps), sockets=[sock]))
