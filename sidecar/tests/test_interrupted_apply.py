"""Kill a worker on either side of a real SQLite or SQLCipher commit."""

import json
import multiprocessing
import os
import sqlite3
import wave
from contextlib import closing
from itertools import count
from pathlib import Path

import pytest
import sqlcipher3
from sqlalchemy import create_engine, event
from sqlalchemy.pool import NullPool
from test_synthetic_collection import _CollectionSession, _engine, _seed_collection

from syncbox import appdb, events_service, library_service, link_recovery, rb, repos
from syncbox.safety import process_guard


def _encrypted_engine(path):
    def connect():
        db = sqlcipher3.connect(str(path))
        db.execute("PRAGMA key = 'synthetic-only'")
        assert db.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal"
        return db

    return create_engine(
        "sqlite://", module=sqlcipher3, creator=connect, poolclass=NullPool
    )


def _use_collection(monkeypatch, path, encrypted):
    def check_path(candidate):
        if Path(candidate).resolve() != path:
            raise AssertionError("Only the synthetic SQLite collection may be opened")

    def read(candidate):
        check_path(candidate)
        return sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)

    monkeypatch.setattr(process_guard, "assert_mutation_ready", check_path)
    if encrypted:
        # Exercise the production URI and SQLCipher reader with a disposable key.
        monkeypatch.setattr(rb, "rekordbox_key", lambda: "synthetic-only")
    else:
        monkeypatch.setattr(rb, "open_readonly", read)
        monkeypatch.setattr(library_service, "open_readonly", read)
    return check_path


def _apply_in_child(root, kind, stop, encrypted):
    path = root / "master.db"
    ids = count(100)
    engine = _encrypted_engine(path) if encrypted else _engine(path)
    _seed_collection(path, ids, engine=engine)
    audio = root / "offline" / "1.wav"
    audio.parent.mkdir()
    with wave.open(str(audio), "wb") as wav:
        wav.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
        wav.writeframes(b"\x00\x00" * 8000)

    def write(candidate):
        check_path(candidate)
        session = _CollectionSession(engine, info={"ids": ids})
        if stop == "before":
            # SQLAlchemy has called the session's before_commit hooks, including
            # the durable intent, but has not called the SQLite driver commit.
            @event.listens_for(engine, "commit")
            def interrupt(connection):
                os._exit(73)
        else:
            # Stop after the driver's commit and before the last connection
            # closes. In WAL mode the committed pages still live in the WAL.
            @event.listens_for(session, "after_commit")
            def interrupt_after_commit(session):
                os._exit(73)

        return session

    with (
        pytest.MonkeyPatch.context() as patches,
        closing(appdb.open_app_db(root / "app.db")) as conn,
    ):
        check_path = _use_collection(patches, path, encrypted)
        service = library_service if kind == "library" else events_service
        patches.setattr(service, "open_rekordbox", write)
        storage = root / "storage"
        cache = rb.SnapshotCache(path)
        args = conn, path, root / "backups", cache, storage
        if kind == "library":
            source = repos.add_source(conn, "s" * 22, tags=["Other"])
            repos.replace_source_tracks(
                conn,
                source["id"],
                [
                    {
                        "spotify_track_id": "track",
                        "status": "matched",
                        "content_id": "1",
                        "tags": ["Other"],
                    },
                ],
            )
            (track,) = repos.list_source_tracks(conn, source["id"])
            library_service.apply_to_rekordbox(*args, [track["id"]])
        else:
            listing = events_service.create_event(conn, storage, "Other")
            events_service.add_track(
                conn, listing, title="Track 1", artist="Synthetic Artist"
            )
            (track,) = events_service.match_event_tracks(conn, listing, cache, storage)
            assert (track["status"], track["content_id"]) == ("matched", "1")
            events_service.apply_event(*args, listing)
    raise AssertionError("The collection commit was not interrupted")


def _check_local(conn, kind, published):
    if kind == "library":
        (track,) = repos.list_tracks(conn)
        expected = "imported"
    else:
        (listing,) = events_service.list_events(conn)
        assert listing["status"] == ("applied" if published else "pending")
        assert bool(listing["applied_at"]) == published
        (track,) = events_service.list_event_tracks(conn, listing["id"])
        expected = "applied"
    assert track["status"] == (expected if published else "matched")
    assert track["content_id"] == "1"


@pytest.mark.parametrize("kind", ["library", "event"])
@pytest.mark.parametrize("stop", ["before", "after"])
@pytest.mark.parametrize("encrypted", [False, True], ids=["sqlite", "sqlcipher-wal"])
def test_recover_interrupted_apply(tmp_path, monkeypatch, kind, stop, encrypted):
    tmp_path = tmp_path / "Collection #1 ?"
    tmp_path.mkdir()
    child = multiprocessing.get_context("spawn").Process(
        target=_apply_in_child, args=(tmp_path, kind, stop, encrypted)
    )
    child.start()
    try:
        child.join(timeout=30)
        assert child.exitcode == 73
    finally:
        if child.is_alive():
            child.kill()
            child.join()
        child.close()

    path = tmp_path / "master.db"
    _use_collection(monkeypatch, path, encrypted)
    tracked = [path]
    if encrypted:
        assert not path.read_bytes().startswith(b"SQLite format 3")
        tracked.append(path.with_name("master.db-wal"))
        if stop == "after":
            assert tracked[-1].stat().st_size > 0
    collection = [p.read_bytes() for p in tracked]
    committed = stop == "after"
    app_path = tmp_path / "app.db"
    with closing(appdb.connect(app_path)) as conn:
        assert link_recovery.pending(conn)
        (payload,) = conn.execute("SELECT payload FROM pending_links").fetchone()
        plan = json.loads(payload)["record"]["plan"]
        assert plan["kind"] == kind and plan["links"] == [[1, "1"]]
        _check_local(conn, kind, published=False)
        # Syncbox is updated before it is opened again: a new column says
        # nothing about the interrupted operation.
        for table in ("events", "event_tracks", "library_tracks"):
            conn.execute(f"ALTER TABLE {table} ADD COLUMN added_later TEXT")
    expected = "repaired" if committed else "uncommitted"
    for outcome in (expected, "clean"):
        # A fresh connection must observe the previous recovery's durable result.
        with closing(appdb.connect(app_path)) as conn:
            assert link_recovery.recover(conn, path, tmp_path / "storage") == outcome
            assert not conn.in_transaction
            assert not link_recovery.pending(conn)
            _check_local(conn, kind, published=committed)
            assert [p.read_bytes() for p in tracked] == collection

    with closing(rb.open_readonly(path)) as db:
        rows = db.execute(
            "SELECT s.ContentID FROM djmdSongMyTag s JOIN djmdMyTag t ON s.MyTagID=t.ID "
            "WHERE t.Name='Other' AND s.rb_local_deleted=0 ORDER BY s.ContentID"
        ).fetchall()
        assert rows == ([("1",), ("2",)] if committed else [("2",)])
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
