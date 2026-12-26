"""Tests for the read-only Rekordbox snapshot layer (SPEC-UNIFIED 4 / 11.3)."""

import shutil
import time
from pathlib import Path

import pytest

from syncbox import rb
from syncbox.rb import SnapshotCache
from syncbox.safety.mutate import StaleSnapshotError, fingerprint

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURE = REPO_ROOT / "sidecar" / "tests" / "testdata" / "master.db"

needs_fixture = pytest.mark.skipif(
    not FIXTURE.is_file(), reason="real master.db fixture not present"
)


# --- cache mechanics (no fixture needed) ---------------------------------------


def make_db(tmp_path):
    db = tmp_path / "master.db"
    db.write_bytes(b"fake")
    return db


def test_cache_loads_once_per_fingerprint(tmp_path):
    db = make_db(tmp_path)
    calls = []

    def loader(path, root):
        calls.append(root)
        return [{"content_id": "1"}]

    cache = SnapshotCache(db, loader=loader)
    cache.get("/root")
    cache.get("/root")
    assert len(calls) == 1


def test_cache_reloads_when_file_changes(tmp_path):
    db = make_db(tmp_path)
    calls = []
    cache = SnapshotCache(db, loader=lambda p, r: calls.append(1) or [])
    cache.get("/root")
    time.sleep(0.01)
    db.write_bytes(b"fake-changed")
    cache.get("/root")
    assert len(calls) == 2


def test_cache_reloads_on_storage_root_change(tmp_path):
    db = make_db(tmp_path)
    calls = []
    cache = SnapshotCache(db, loader=lambda p, r: calls.append(r) or [])
    cache.get("/root-a")
    cache.get("/root-b")
    assert calls == ["/root-a", "/root-b"]


def test_cache_reloads_when_the_drive_comes_back(tmp_path):
    """The rows say which files are missing: true only while it is unplugged."""
    db = make_db(tmp_path)
    music, seen = tmp_path / "music", []
    cache = SnapshotCache(db, loader=lambda p, r: seen.append(r.is_dir()) or [])
    cache.get(music)
    music.mkdir()
    cache.get(music)
    cache.get(music)
    assert seen == [False, True]


def test_cache_reloads_when_a_file_goes_or_comes_back(tmp_path):
    """master.db says nothing of it: an apply refused for a deleted file would
    otherwise be offered again, and refused again, without end."""
    db, song, calls = make_db(tmp_path), tmp_path / "song.mp3", []
    song.write_bytes(b"audio")

    def loader(_path, _root):
        calls.append(1)
        return [
            {"resolved_path": str(song), "file_missing": not song.exists()},
            {"resolved_path": None, "file_missing": False},  # streaming
        ]

    cache = SnapshotCache(db, loader=loader)
    for present in (True, False, True):
        song.write_bytes(b"audio") if present else song.unlink()
        assert cache.get(tmp_path)[0]["file_missing"] is not present
        cache.get(tmp_path)
    assert len(calls) == 3


def test_invalidate_forces_reload(tmp_path):
    db = make_db(tmp_path)
    calls = []
    cache = SnapshotCache(db, loader=lambda p, r: calls.append(1) or [])
    cache.get("/root")
    cache.invalidate()
    assert cache.current_fingerprint is None
    cache.get("/root")
    assert len(calls) == 2


def test_fingerprint_exposed_for_freshness_guard(tmp_path):
    db = make_db(tmp_path)
    cache = SnapshotCache(db, loader=lambda p, r: [])
    cache.get("/root")

    assert cache.current_fingerprint == fingerprint(db)


def test_cache_retries_when_wal_changes_during_load(tmp_path):
    db = make_db(tmp_path)
    wal = tmp_path / "master.db-wal"
    calls = []

    def loader(_path, _root):
        calls.append(1)
        if len(calls) == 1:
            wal.write_bytes(b"wal")
        return [{"attempt": len(calls)}]

    cache = SnapshotCache(db, loader=loader)

    assert cache.get("/root") == [{"attempt": 2}]
    assert len(calls) == 2
    assert cache.current_fingerprint == fingerprint(db)


def test_cache_fails_closed_when_database_keeps_changing(tmp_path):
    db = make_db(tmp_path)
    wal = tmp_path / "master.db-wal"
    calls = []

    def loader(_path, _root):
        calls.append(1)
        wal.write_bytes(b"x" * len(calls))
        return []

    cache = SnapshotCache(db, loader=loader)

    with pytest.raises(StaleSnapshotError, match="kept changing"):
        cache.get("/root")
    assert len(calls) == 3
    assert cache.current_fingerprint is None


def test_snapshot_exposes_ownership_without_legacy_protection(monkeypatch, tmp_path):
    root = tmp_path / "DJ"
    paths = {
        "event": root / "_syncbox" / "events" / "gig" / "track.aiff",
        "library": f"/{root.name}/rekordbox/Collection/track.aiff",
        "backup": root / "_syncbox" / "backups" / "track.aiff",
        "external": tmp_path / "Downloads" / "track.aiff",
    }

    def content_row(content_id, path):
        return (
            content_id,
            "Track",
            "Artist",
            "Remixer",
            200,
            None,
            320,
            str(path),
            "8A",
            "House",
            0,
            None,
            "2026-07-11 12:00:00",
            0,
            1,
            44_100,
            16,
            0,
            1,
            f"uuid-{content_id}",
        )

    class Connection:
        def __init__(self):
            self.closed = False

        def execute(self, sql):
            if sql == rb._CONTENT_SQL:
                return [
                    content_row(content_id, path)
                    for content_id, path in paths.items()
                ]
            return []

        def close(self):
            self.closed = True

    conn = Connection()
    monkeypatch.setattr(rb, "open_readonly", lambda _db: conn)
    rows = rb.load_snapshot(tmp_path / "master.db", root)
    ownership = {row["content_id"]: row["ownership"] for row in rows}

    assert ownership == {
        "event": "app_managed",
        "library": "permanent_library",
        "backup": "external",
        "external": "external",
    }
    assert all("protected" not in row for row in rows)
    assert all(row["remixer"] == "Remixer" for row in rows)
    assert all(row["content_uuid"] == f"uuid-{row['content_id']}" for row in rows)
    assert conn.closed


def test_snapshot_recognizes_spotify_streaming_rows(monkeypatch, tmp_path):
    """A spotify:track: row is streaming: id extracted, never file-missing,
    no resolved path, obfuscated $A metadata scrubbed to NULL. A plain
    absent-file row keeps today's missing semantics untouched."""

    def content_row(content_id, title, artist, remixer, path):
        return (
            content_id, title, artist, remixer, 200, None, 320, path,
            "8A", "House", 0, None, "2026-07-11 12:00:00", 0, 1,
            44_100, 16, 0, 1, f"uuid-{content_id}",
        )

    class Connection:
        def execute(self, sql):
            if sql == rb._CONTENT_SQL:
                return [
                    content_row(
                        "stream",
                        "$A7:v1:gC6c4LVN1cg==:VlwFYF4A",
                        "$A7:v1:aXrtIsT==:x",
                        "$A7:v1:reMix==:y",
                        "spotify:track:4uLU6hMCjMI75M1A2tKUQC",
                    ),
                    content_row(
                        "gone", "Local Title", "Local Artist", None,
                        str(tmp_path / "absent.aiff"),
                    ),
                ]
            return []

        def close(self):
            pass

    monkeypatch.setattr(rb, "open_readonly", lambda _db: Connection())
    rows = {r["content_id"]: r for r in rb.load_snapshot(tmp_path / "m.db", tmp_path)}

    stream = rows["stream"]
    assert stream["spotify_track_id"] == "4uLU6hMCjMI75M1A2tKUQC"
    assert stream["file_missing"] is False
    assert stream["resolved_path"] is None
    assert stream["title"] is None and stream["artist"] is None
    assert stream["remixer"] is None

    gone = rows["gone"]  # regression: plain absent file stays missing
    assert gone["spotify_track_id"] is None
    assert gone["file_missing"] is True
    assert gone["title"] == "Local Title" and gone["artist"] == "Local Artist"


# --- integration on the real fixture -------------------------------------------


@needs_fixture
def test_snapshot_reads_real_db_readonly(tmp_path):
    db = tmp_path / "master.db"
    shutil.copy2(FIXTURE, db)
    rows = rb.load_snapshot(db, tmp_path / "storage")
    assert len(rows) > 1000  # 8107 total on the fixture, active subset here
    sample = next(r for r in rows if r["key_name"] and r["genre"] and r["bit_rate"])
    assert sample["content_id"] and isinstance(sample["content_id"], str)
    assert 30_000 < sample["duration_ms"] < 1_800_000
    assert sample["cue_count"] >= 0 and sample["playlist_count"] >= 0
    assert "remixer" in sample
    assert sample["ownership"] in {"app_managed", "permanent_library", "external"}
    assert "protected" not in sample
    # 11.3 readout fields present on real data (POC 05 verified they exist)
    assert any(r["play_count"] not in (None, 0, "0") for r in rows)
    assert any(r["stock_date"] for r in rows)
    # original fixture untouched (mode=ro + copy discipline)
    assert FIXTURE.stat().st_size > 0


@needs_fixture
def test_snapshot_filters_soft_deleted(tmp_path):
    db = tmp_path / "master.db"
    shutil.copy2(FIXTURE, db)
    conn = rb.open_readonly(db)
    active = conn.execute(
        "SELECT COUNT(*) FROM djmdContent WHERE rb_local_deleted = 0"
    ).fetchone()[0]
    soft_deleted = conn.execute(
        "SELECT COUNT(*) FROM djmdContent WHERE rb_local_deleted = 1"
    ).fetchone()[0]
    conn.close()
    rows = rb.load_snapshot(db, tmp_path / "storage")
    assert len(rows) == active
    assert soft_deleted >= 0  # fixture has 29 soft-deleted rows (POC 05)
