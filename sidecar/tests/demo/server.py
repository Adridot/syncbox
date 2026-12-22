"""Run the real engine on three made-up nights, away from any real data.

    uv run --locked python tests/demo/server.py [--reset]

then `pnpm --dir ui dev` and http://localhost:5173. The databases live in a
temporary folder of their own, the collection is the short list of nights.json
and the "Rekordbox database" is a text file: nothing here can reach a real
Rekordbox, Spotify or the settings of an installed Syncbox.
"""

import asyncio
import contextlib
import json
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[2] / "src"))  # run as a script, outside pytest

from syncbox import api, appdb, server  # noqa: E402

NIGHTS = json.loads((Path(__file__).parent / "nights.json").read_text(encoding="utf-8"))
HOME = Path(tempfile.gettempdir()) / "syncbox-demo"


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


def deps_in(home: Path) -> api.Deps:
    storage = home / "music"
    storage.mkdir(parents=True, exist_ok=True)
    collection = home / "not-a-rekordbox-database.txt"
    collection.write_text("demo\n")
    conn = appdb.open_app_db(home / "syncbox.db")
    if not conn.execute("SELECT 1 FROM events").fetchone():
        seed(conn, storage)
    deps = api.Deps(conn, cache=Collection(), app_db_path=home / "syncbox.db")
    deps.settings.update({"rekordbox_db_path": str(collection), "storage_root": str(storage)})
    return deps


if __name__ == "__main__":
    with contextlib.closing(server.bind_api_socket()) as sock:
        if "--reset" in sys.argv:
            shutil.rmtree(HOME, ignore_errors=True)
        print(f"Demo nights in {HOME}, on http://{server.HOST}:{server.PORT}")
        asyncio.run(server.serve(api.build_app(deps_in(HOME)), sockets=[sock]))
