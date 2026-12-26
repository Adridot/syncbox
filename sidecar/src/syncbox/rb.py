"""Rekordbox snapshot - read-once, cached on the mutate fingerprint
(SPEC-UNIFIED 4 "Track Rekordbox", 11.3 readout fields).

The snapshot reads through a raw sqlcipher3 connection opened mode=ro: the
SQLite layer itself refuses writes (POC #9 pattern), so no read path can
ever mutate master.db. The SQLCipher key is the public constant shipped by
pyrekordbox (research 00_RB: it is not a lock), obtained programmatically -
never persisted by Syncbox.

Write paths do NOT live here: every mutation goes through pyrekordbox
inside the safety.mutate unit-of-work.
"""

import logging
import os
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from datetime import datetime
from pathlib import Path

import sqlcipher3
from pyrekordbox.masterdb.database import BLOB
from pyrekordbox.utils import deobfuscate

from syncbox.safety.mutate import StaleSnapshotError, fingerprint
from syncbox.safety.paths import classify_ownership, resolve_stored_path, tcc_exists
from syncbox.spotify import SPOTIFY_TRACK_PREFIX, scrub_obfuscated, spotify_id_from_path


log = logging.getLogger(__name__)


def rekordbox_key() -> str:
    return deobfuscate(BLOB)


def open_readonly(db_path) -> sqlcipher3.Connection:
    conn = sqlcipher3.connect(f"{Path(db_path).resolve().as_uri()}?mode=ro", uri=True)
    # Text-passphrase form - pyrekordbox applies the key the same way.
    conn.execute(f"PRAGMA key = '{rekordbox_key()}'")
    return conn


_LOCAL = f"rb_local_deleted = 0 AND COALESCE(FolderPath, '') NOT LIKE '{SPOTIFY_TRACK_PREFIX}%'"


def count_rows(db_path) -> dict | None:
    """Tracks and playlists of a Rekordbox database, or None when it cannot be
    read. As in Collection, a streaming reference is not a track, nor a folder
    (Attribute 1) a playlist."""
    try:
        with closing(open_readonly(db_path)) as conn:
            return {
                name: conn.execute(sql).fetchone()[0]
                for name, sql in {
                    "tracks": f"SELECT COUNT(*) FROM djmdContent WHERE {_LOCAL}",
                    "playlists": "SELECT COUNT(*) FROM djmdPlaylist"
                    " WHERE COALESCE(rb_local_deleted, 0) = 0 AND COALESCE(Attribute, 0) != 1",
                }.items()
            }
    except (OSError, sqlcipher3.DatabaseError, sqlite3.DatabaseError) as exc:
        log.warning("a Rekordbox database could not be counted (%s)", type(exc).__name__)
        return None


def _review_rows(cursor, *, ignore=()):
    """Keep the field names across schema versions, excluding sync bookkeeping.
    The first column identifies the track, even for the rows attached to it."""
    skipped = {"usn", "created_at", "updated_at", *ignore}
    fields = sorted(
        (name, i) for i, (name, *_) in enumerate(cursor.description[1:], start=1)
        if not name.startswith("rb_") and name not in skipped
    )
    names = tuple(name for name, _ in fields)
    for row in cursor:
        yield row[0], (names, tuple(row[i] for _, i in fields))


def _marks(conn) -> dict:
    """One read snapshot per database. A renamed artist, tag or playlist
    changes what the user sees even when its ID stays the same."""
    conn.execute("BEGIN")
    tracks = conn.execute(f"""
        SELECT c.ID, c.*, a.Name AS artist, r.Name AS remixer, o.Name AS original_artist,
               w.Name AS composer, b.Name AS album, aa.Name AS album_artist, g.Name AS genre,
               k.ScaleName AS musical_key, l.Name AS label, col.ColorCode, col.Commnt AS color_name
        FROM (SELECT * FROM djmdContent WHERE {_LOCAL}) c
        LEFT JOIN djmdArtist a ON a.ID = c.ArtistID AND a.rb_local_deleted = 0
        LEFT JOIN djmdArtist r ON r.ID = c.RemixerID AND r.rb_local_deleted = 0
        LEFT JOIN djmdArtist o ON o.ID = c.OrgArtistID AND o.rb_local_deleted = 0
        LEFT JOIN djmdArtist w ON w.ID = c.ComposerID AND w.rb_local_deleted = 0
        LEFT JOIN djmdAlbum b ON b.ID = c.AlbumID AND b.rb_local_deleted = 0
        LEFT JOIN djmdArtist aa ON aa.ID = b.AlbumArtistID AND aa.rb_local_deleted = 0
        LEFT JOIN djmdGenre g ON g.ID = c.GenreID AND g.rb_local_deleted = 0
        LEFT JOIN djmdKey k ON k.ID = c.KeyID AND k.rb_local_deleted = 0
        LEFT JOIN djmdLabel l ON l.ID = c.LabelID AND l.rb_local_deleted = 0
        LEFT JOIN djmdColor col ON col.ID = c.ColorID AND col.rb_local_deleted = 0
    """)
    marks = {track: [values] for track, values in _review_rows(tracks)}
    # Keep every occurrence, independent of insertion order or the IDs of
    # recreated links. TrackNo is part of each occurrence, including repeats.
    for sql in (
        "SELECT ContentID, * FROM djmdCue WHERE rb_local_deleted = 0",
        """SELECT s.ContentID, s.MyTagID, s.TrackNo, t.Name, t.ParentID, p.Name AS category
           FROM djmdSongMyTag s JOIN djmdMyTag t ON t.ID = s.MyTagID
           LEFT JOIN djmdMyTag p ON p.ID = t.ParentID AND p.rb_local_deleted = 0
           WHERE s.rb_local_deleted = 0 AND t.rb_local_deleted = 0""",
        """SELECT s.ContentID, s.PlaylistID, s.TrackNo, p.Name, p.ParentID, p.Attribute,
                  p.SmartList, f.Name AS folder
           FROM djmdSongPlaylist s JOIN djmdPlaylist p ON p.ID = s.PlaylistID
           LEFT JOIN djmdPlaylist f ON f.ID = p.ParentID AND f.rb_local_deleted = 0
           WHERE s.rb_local_deleted = 0 AND COALESCE(p.rb_local_deleted, 0) = 0""",
    ):
        found = defaultdict(Counter)
        for track, values in _review_rows(
            conn.execute(sql), ignore=("ID", "UUID", "ContentID", "ContentUUID")
        ):
            if track in marks:
                found[track][values] += 1
        for track, mark in marks.items():
            mark.append(found.get(track))
    return marks


def count_changed(db_path, other) -> int | None:
    """How many tracks two states of the collection do not share: two equal
    totals can hide a hundred corrected names. None when one cannot be read."""
    try:
        with closing(open_readonly(db_path)) as one:
            now = _marks(one)
        with closing(open_readonly(other)) as two:
            then = _marks(two)
    except (OSError, sqlcipher3.DatabaseError, sqlite3.DatabaseError) as exc:
        log.warning("two Rekordbox databases could not be compared (%s)", type(exc).__name__)
        return None
    return sum(now.get(track) != then.get(track) for track in now.keys() | then.keys())


_CONTENT_SQL = """
SELECT c.ID, c.Title, a.Name AS artist, r.Name AS remixer, c.Length, c.ISRC, c.BitRate,
       c.FolderPath, k.ScaleName, g.Name AS genre, c.DJPlayCount,
       c.StockDate, c.created_at, c.Rating, c.FileSize, c.SampleRate,
       c.BitDepth, c.FileType, c.Analysed, c.UUID
FROM djmdContent c
LEFT JOIN djmdArtist a ON a.ID = c.ArtistID
LEFT JOIN djmdArtist r ON r.ID = c.RemixerID
LEFT JOIN djmdKey k ON k.ID = c.KeyID
LEFT JOIN djmdGenre g ON g.ID = c.GenreID
WHERE c.rb_local_deleted = 0
"""

_COUNT_SQL = {
    "cue_count": "SELECT ContentID, COUNT(*) FROM djmdCue WHERE rb_local_deleted = 0 GROUP BY ContentID",
    "playlist_count": "SELECT ContentID, COUNT(*) FROM djmdSongPlaylist WHERE rb_local_deleted = 0 GROUP BY ContentID",
}

# where each track is, for what a merge moves
_PLACE_SQL = """
SELECT s.ContentID, p.ID, p.Name, s.TrackNo
FROM djmdSongPlaylist s JOIN djmdPlaylist p ON p.ID = s.PlaylistID
WHERE s.rb_local_deleted = 0 AND COALESCE(p.rb_local_deleted, 0) = 0
ORDER BY p.Name, p.ID, s.TrackNo
"""

_TAG_SQL = """
SELECT s.ContentID, t.Name, t.ID
FROM djmdSongMyTag s JOIN djmdMyTag t ON t.ID = s.MyTagID
WHERE s.rb_local_deleted = 0 AND t.rb_local_deleted = 0
"""


def _epoch(value) -> int:
    if not value:
        return 0
    try:
        return int(datetime.fromisoformat(str(value).split("+")[0].strip()).timestamp())
    except ValueError:
        return 0


def load_snapshot(db_path, storage_root) -> list[dict]:
    """All active (non-soft-deleted) content rows as plain dicts."""
    conn = open_readonly(db_path)
    try:
        counts = {name: dict(conn.execute(sql)) for name, sql in _COUNT_SQL.items()}
        tags, tag_ids = {}, {}
        for content_id, name, tag_id in conn.execute(_TAG_SQL):
            tags.setdefault(content_id, []).append(name)
            tag_ids.setdefault(content_id, []).append(str(tag_id))
        places = {}
        for content_id, playlist_id, name, position in conn.execute(_PLACE_SQL):
            places.setdefault(content_id, {}).setdefault(
                str(playlist_id), {"id": str(playlist_id), "name": name, "positions": []}
            )["positions"].append(position)
        rows = []
        for (
            content_id, title, artist, remixer, length, isrc, bit_rate, folder_path,
            scale_name, genre, play_count, stock_date, created_at, rating,
            file_size, sample_rate, bit_depth, file_type, analysed, content_uuid,
        ) in conn.execute(_CONTENT_SQL):
            # A Spotify streaming reference has NO local file: no resolved
            # path, and by definition never a missing file.
            spotify_track_id = spotify_id_from_path(folder_path)
            resolved = (
                resolve_stored_path(folder_path, storage_root)
                if folder_path and spotify_track_id is None
                else None
            )
            rows.append(
                {
                    "content_id": str(content_id),
                    "content_uuid": content_uuid,
                    "title": scrub_obfuscated(title),
                    "artist": scrub_obfuscated(artist),
                    "remixer": scrub_obfuscated(remixer),
                    "duration_ms": int(length * 1000) if length else 0,
                    "isrc": isrc,
                    "bit_rate": bit_rate,
                    "file_path": folder_path,
                    "spotify_track_id": spotify_track_id,
                    "resolved_path": str(resolved) if resolved else None,
                    "file_missing": (
                        not tcc_exists(resolved)
                        if resolved
                        else spotify_track_id is None
                    ),
                    "ownership": (
                        classify_ownership(folder_path, storage_root, resolved)
                        if folder_path
                        else "external"
                    ),
                    "key_name": scale_name,
                    "genre": genre,
                    "play_count": play_count,
                    "stock_date": stock_date,
                    "date_created": created_at,
                    "date_created_order": _epoch(created_at),
                    "rating": rating,
                    "file_size": file_size,
                    "sample_rate": sample_rate,
                    "bit_depth": bit_depth,
                    "file_type": file_type,
                    "analysed": analysed,
                    "cue_count": counts["cue_count"].get(content_id, 0),
                    "playlist_count": counts["playlist_count"].get(content_id, 0),
                    "tags": tags.get(content_id, []),
                    # in the same order: two tags can have the same name
                    "tag_ids": tag_ids.get(content_id, []),
                    "playlists": list(places.get(content_id, {}).values()),
                }
            )
        return rows
    finally:
        conn.close()


def _places(storage_root):
    """What file_missing depends on besides master.db: a drive that comes or
    goes makes the rows old, and does not touch the collection."""
    try:
        mounted = sorted(os.listdir("/Volumes"))
    except OSError:
        mounted = []
    return str(storage_root), os.path.isdir(storage_root), mounted


def _files_changed(rows) -> bool:
    """A file deleted, moved or put back leaves no trace in master.db either:
    without this a track sent back to 'missing' would match its old row again.

    ponytail: one stat a row at each read, 10 ms for 1500 on a local disk; ask
    once per request if a network drive ever makes it felt."""
    return any(
        row.get("resolved_path")
        and tcc_exists(Path(row["resolved_path"])) == row["file_missing"]
        for row in rows
    )


class SnapshotCache:
    """Read-once cache keyed on the (mtime,size) fingerprint of
    master.db(+wal) - the same normalized fingerprint the mutate freshness
    guard uses, so 'what the dry-run saw' and 'what mutate re-asserts' can
    never diverge - and on the drives and files present, as the rows say which
    files are missing. Plug .invalidate into mutate(invalidate_cache=...)."""

    def __init__(self, db_path, loader=load_snapshot):
        self._db_path = Path(db_path)
        self._loader = loader
        self._fingerprint = None
        self._places = None
        self._rows = None

    def get(self, storage_root) -> list[dict]:
        current = fingerprint(self._db_path)
        places = _places(storage_root)
        if (
            self._rows is None
            or current != self._fingerprint
            or places != self._places
            or _files_changed(self._rows)
        ):
            for _ in range(3):
                rows = self._loader(self._db_path, storage_root)
                after = fingerprint(self._db_path)
                if current == after:
                    self._rows = rows
                    self._fingerprint = after
                    self._places = places
                    break
                current = after
            else:
                raise StaleSnapshotError(
                    f"{self._db_path} kept changing while its snapshot was loaded; "
                    "nothing was written. Retry when Rekordbox is fully closed."
                )
        return self._rows

    @property
    def current_fingerprint(self):
        """Fingerprint the cached rows were loaded under - THE
        expected_fingerprint to pass to mutate() for dry-run freshness."""
        return self._fingerprint

    def invalidate(self) -> None:
        self._rows = None
        self._fingerprint = None
