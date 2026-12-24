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
from syncbox.safety.mutate import StaleSnapshotError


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


def _interrupt(tmp_path, kind, stop, encrypted):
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


@pytest.mark.parametrize("kind", ["library", "event"])
def test_an_apply_nobody_can_prove_is_settled_by_the_user(tmp_path, monkeypatch, kind):
    _interrupt(tmp_path, kind, "after", False)
    path, storage = tmp_path / "master.db", tmp_path / "storage"
    _use_collection(monkeypatch, path, False)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("UPDATE djmdContent SET ISRC = 'later'")
    with closing(appdb.connect(tmp_path / "app.db")) as conn:
        assert link_recovery.recover(conn, path, storage) == ("blocked", "collection_changed")
        seen = link_recovery.review(conn, path, storage)
        (row,) = seen["rows"]
        assert (row["id"], row["state"], row["found"]["file"]) == ("1", "applied", "1.wav")
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("UPDATE djmdContent SET ISRC = 'later still'")
        with pytest.raises(StaleSnapshotError):  # what was looked at is not there any more
            link_recovery.accept(conn, path, storage, seen["token"], {"1": True})
        _check_local(conn, kind, published=False)
        token = link_recovery.review(conn, path, storage)["token"]
        collection = path.read_bytes()
        assert link_recovery.accept(conn, path, storage, token, {"1": True}) == (1, 0)
        assert path.read_bytes() == collection
        assert not link_recovery.pending(conn)
        _check_local(conn, kind, published=True)


@pytest.fixture(params=["library", "event"])
def cut(request, tmp_path, monkeypatch):
    """Rekordbox took the track, Syncbox does not know it."""
    _interrupt(tmp_path, request.param, "after", False)
    path = tmp_path / "master.db"
    _use_collection(monkeypatch, path, False)
    with closing(appdb.connect(tmp_path / "app.db")) as conn:
        yield request.param, conn, path, tmp_path / "storage"


def test_an_audio_file_replaced_since_proves_nothing(cut):
    kind, conn, path, storage = cut
    audio = path.parent / "offline" / "1.wav"
    data = audio.read_bytes()
    audio.rename(audio.with_name("old.wav"))
    audio.write_bytes(data)  # the same sound, another file
    assert link_recovery.recover(conn, path, storage) == ("blocked", "audio_changed")
    _check_local(conn, kind, published=False)


@pytest.mark.parametrize("state, sql", [
    ("absent", "UPDATE djmdContent SET rb_local_deleted = 1 WHERE ID = '1'"),
    ("untagged", "DELETE FROM djmdSongMyTag WHERE ContentID = '1'"),
    ("changed", None),
])
def test_only_the_track_that_was_sent_can_be_linked(cut, state, sql):
    kind, conn, path, storage = cut
    if sql:
        with closing(sqlite3.connect(path)) as db, db:
            db.execute(sql)
    else:
        conn.execute(f"UPDATE {'event' if kind == 'event' else 'library'}_tracks SET content_id = '2'")
    seen = link_recovery.review(conn, path, storage)
    assert [row["state"] for row in seen["rows"]] == [state]
    with pytest.raises(ValueError, match="possible answer"):
        link_recovery.accept(conn, path, storage, seen["token"], {"1": True})
    assert link_recovery.pending(conn)


@pytest.mark.parametrize("closed_checks", [0, 1])
def test_nothing_is_accepted_with_rekordbox_open(cut, monkeypatch, closed_checks):
    """Neither open from the start, nor opened while the answers are recorded."""
    kind, conn, path, storage = cut
    token = link_recovery.review(conn, path, storage)["token"]
    left = [None] * closed_checks

    def check(_):
        if not left:
            raise process_guard.MutationBlockedError()
        left.pop()

    monkeypatch.setattr(process_guard, "assert_mutation_ready", check)
    with pytest.raises(process_guard.MutationBlockedError):
        link_recovery.accept(conn, path, storage, token, {"1": True})
    assert link_recovery.pending(conn)
    _check_local(conn, kind, published=False)


def test_nothing_is_accepted_if_the_collection_moves_meanwhile(cut, monkeypatch):
    kind, conn, path, storage = cut
    token = link_recovery.review(conn, path, storage)["token"]
    reads = count()
    monkeypatch.setattr(link_recovery, "fingerprint", lambda _: next(reads))
    with pytest.raises(StaleSnapshotError):
        link_recovery.accept(conn, path, storage, token, {"1": True})
    assert link_recovery.pending(conn)
    _check_local(conn, kind, published=False)


@pytest.mark.parametrize("kind", ["library", "event"])
@pytest.mark.parametrize("stop", ["before", "after"])
@pytest.mark.parametrize("encrypted", [False, True], ids=["sqlite", "sqlcipher-wal"])
def test_recover_interrupted_apply(tmp_path, monkeypatch, kind, stop, encrypted):
    tmp_path = tmp_path / "Collection #1 ?"
    tmp_path.mkdir()
    _interrupt(tmp_path, kind, stop, encrypted)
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
        told = link_recovery.describe(conn)
        assert (told["kind"], told["track_ids"], told["name"]) == (
            kind, [1], "Other" if kind == "event" else None)
        assert told["titles"] == (["Track 1"] if kind == "event" else [None])
        # Syncbox is updated before it is opened again: a new column says
        # nothing about the interrupted operation.
        for table in ("events", "event_tracks", "library_tracks"):
            conn.execute(f"ALTER TABLE {table} ADD COLUMN added_later TEXT")
    expected = "repaired" if committed else "uncommitted"
    for outcome in (expected, "clean"):
        # A fresh connection must observe the previous recovery's durable result.
        with closing(appdb.connect(app_path)) as conn:
            assert link_recovery.recover(conn, path, tmp_path / "storage") == (outcome, None)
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
