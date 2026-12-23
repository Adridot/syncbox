"""Focused tests for exact event-delete plans and retained-track safety."""

import json
import shutil
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

from syncbox import appdb, event_delete
from syncbox.events_service import create_event
from syncbox.platform_os import PermanentDeleteConsentRequired
from syncbox.rb_write import smartlist_payload
from syncbox.safety.mutate import StaleSnapshotError
from syncbox.safety.paths import canonical_key


class FakeCache:
    def __init__(self):
        self.invalidated = 0

    def invalidate(self):
        self.invalidated += 1


@pytest.fixture
def conn(tmp_path):
    connection = appdb.open_app_db(tmp_path / "app.db")
    yield connection
    connection.close()


@pytest.fixture(autouse=True)
def nothing_played(monkeypatch):
    """No collection here: test_remove_review.py has a real one."""
    monkeypatch.setattr(event_delete, "_still_played", lambda *args: {})


def _plan(event, staging_file: Path | None = None) -> dict:
    artifacts = [str(staging_file)] if staging_file is not None else []
    cleanup_files = (
        [event_delete._file_state(staging_file, with_hash=True)]
        if staging_file is not None
        else []
    )
    return {
        "dry_run": True,
        "plan_version": event_delete.DELETE_PLAN_VERSION,
        "event_id": event["id"],
        "event_name": event["name"],
        "fingerprint": [["1", "2"]],
        "tag_id": None,
        "event_mytag": None,
        "tracks": [],
        "playlists": [],
        "xml_artifacts": [],
        "staging_artifacts": artifacts,
        "expected_file_deletions": artifacts,
        "unresolved": [],
        "validation": {
            "db_fingerprint": [["1", "2"]],
            "sources": [],
            "destinations": [],
            "active_mytags": [],
            "support_files": [],
            "cleanup_files": cleanup_files,
        },
    }


def test_collision_policy_reuses_only_unreferenced_identical_file(tmp_path):
    source = tmp_path / "staging" / "Track.mp3"
    collection = tmp_path / "Collection"
    source.parent.mkdir()
    collection.mkdir()
    source.write_bytes(b"same")
    existing = collection / source.name
    existing.write_bytes(b"same")

    destination, reused, inspected, source_state = event_delete._migration_destination(
        source, "10", collection, [], tmp_path
    )
    assert destination == existing
    assert reused is True
    assert inspected[-1]["sha256"] == source_state["sha256"]

    destination, reused, _, _ = event_delete._migration_destination(
        source, "10", collection, [("99", str(existing))], tmp_path
    )
    assert destination == collection / "Track - 2.mp3"
    assert reused is False


def test_collision_policy_never_overwrites_different_content(tmp_path):
    source = tmp_path / "staging" / "Track.mp3"
    collection = tmp_path / "Collection"
    source.parent.mkdir()
    collection.mkdir()
    source.write_bytes(b"new")
    (collection / source.name).write_bytes(b"old")
    (collection / "Track - 2.mp3").write_bytes(b"also-old")

    destination, reused, inspected, _ = event_delete._migration_destination(
        source, "10", collection, [], tmp_path
    )
    assert destination == collection / "Track - 3.mp3"
    assert reused is False
    assert [state["path"] for state in inspected] == [
        str(collection / "Track.mp3"),
        str(collection / "Track - 2.mp3"),
        str(collection / "Track - 3.mp3"),
    ]


def test_collision_policy_reserves_destinations_between_tracks(tmp_path):
    source = tmp_path / "staging" / "Track.mp3"
    collection = tmp_path / "Collection"
    source.parent.mkdir()
    collection.mkdir()
    source.write_bytes(b"same")
    existing = collection / source.name
    existing.write_bytes(b"same")

    destination, reused, _, _ = event_delete._migration_destination(
        source,
        "11",
        collection,
        [],
        tmp_path,
        {canonical_key(existing, tmp_path)},
    )
    assert destination == collection / "Track - 2.mp3"
    assert reused is False


def test_anlz_paths_match_pyrekordbox_directory_enumeration(tmp_path):
    db_path = tmp_path / "master.db"
    analysis = tmp_path / "share" / "PIONEER" / "0001"
    analysis.mkdir(parents=True)
    actual_dat = analysis / "ANLZ9999.DAT"
    actual_ext = analysis / "ANLZ1234.EXT"
    actual_dat.write_bytes(b"dat")
    actual_ext.write_bytes(b"ext")

    paths = event_delete._anlz_paths(
        db_path, "PIONEER/0001/ANLZ0000.DAT"
    )
    assert paths == [actual_dat, actual_ext]


def test_the_playlists_of_an_event_are_its_own_even_moved_and_never_the_users():
    db = sqlite3.connect(":memory:")
    db.execute(
        "CREATE TABLE djmdPlaylist (ID TEXT, Name TEXT, ParentID TEXT, "
        "Attribute INTEGER, SmartList TEXT, rb_local_deleted INTEGER)"
    )
    db.executemany(
        "INSERT INTO djmdPlaylist VALUES (?, ?, ?, ?, ?, 0)",
        [
            ("folder", "Event Imports", "root", 1, None),
            ("1", "My Event", "folder", 4, None),
            ("2", "My Event", "elsewhere", 4, smartlist_payload("2", "42")),  # moved by the user
            ("3", "My Event", "root", 4, smartlist_payload("3", "43")),  # one of the user's
            ("4", "My Event", "folder", 0, None),
        ],
    )
    found = event_delete._event_playlists(
        lambda sql, params: db.execute(sql, params).fetchall(), "My Event", "42"
    )
    db.close()
    assert [one["playlist_id"] for one in found] == ["1", "2"]


def test_plan_rejects_staging_or_collection_symlink_escape(tmp_path):
    storage = tmp_path / "storage"
    events = storage / "_syncbox" / "events"
    events.mkdir(parents=True)
    outside = tmp_path / "outside"
    outside.mkdir()
    staging_link = events / "event"
    staging_link.symlink_to(outside, target_is_directory=True)
    event = {
        "id": 1,
        "name": "Event",
        "default_tag": "Event",
        "staging_dir": str(staging_link),
    }
    with pytest.raises(event_delete.EventMigrationError, match="symbolic link"):
        event_delete.build_plan(
            lambda *args: [], event, storage, tmp_path / "master.db", [["1", "2"]], ({}, {})
        )

    staging_link.unlink()
    staging_link.mkdir()
    (storage / "rekordbox").mkdir()
    (storage / "rekordbox" / "Collection").symlink_to(
        outside, target_is_directory=True
    )
    with pytest.raises(event_delete.EventMigrationError, match="symbolic-link"):
        event_delete.build_plan(
            lambda *args: [], event, storage, tmp_path / "master.db", [["1", "2"]], ({}, {})
        )


def test_copy_publishes_verified_destination_and_keeps_source(tmp_path):
    source = tmp_path / "staging" / "Track.mp3"
    destination = tmp_path / "Collection" / source.name
    source.parent.mkdir()
    source.write_bytes(b"audio")
    expected = {"content_id": "10", **event_delete._file_state(source)}
    track = {
        "source_path": str(source),
        "destination_path": str(destination),
        "destination_reused": False,
    }

    published, created, digest = event_delete._copy_migration(track, expected)
    assert published == destination
    assert created is True
    assert destination.read_bytes() == source.read_bytes() == b"audio"
    assert event_delete._sha256(destination) == digest


def test_copy_checksum_mismatch_keeps_source_and_publishes_nothing(
    tmp_path, monkeypatch
):
    source = tmp_path / "staging" / "Track.mp3"
    destination = tmp_path / "Collection" / source.name
    source.parent.mkdir()
    source.write_bytes(b"audio")
    expected = {"content_id": "10", **event_delete._file_state(source)}
    actual_sha256 = event_delete._sha256

    def mismatched_temp(path):
        if Path(path).name.startswith(".syncbox-migrate-"):
            return "0" * 64
        return actual_sha256(path)

    monkeypatch.setattr(event_delete, "_sha256", mismatched_temp)
    with pytest.raises(event_delete.EventMigrationError, match="checksum"):
        event_delete._copy_migration(
            {
                "source_path": str(source),
                "destination_path": str(destination),
                "destination_reused": False,
            },
            expected,
        )
    assert source.read_bytes() == b"audio"
    assert not destination.exists()
    assert not list(destination.parent.glob(".syncbox-migrate-*"))


def test_copy_write_failure_keeps_source_and_publishes_nothing(tmp_path, monkeypatch):
    source = tmp_path / "staging" / "Track.mp3"
    destination = tmp_path / "Collection" / source.name
    source.parent.mkdir()
    source.write_bytes(b"audio")
    expected = {"content_id": "10", **event_delete._file_state(source)}
    original_fdopen = event_delete.os.fdopen

    class FailingOutput:
        def __init__(self, descriptor, mode):
            self.stream = original_fdopen(descriptor, mode)

        def __enter__(self):
            return self

        def __exit__(self, *args):
            self.stream.close()

        def write(self, block):
            raise OSError("copy failed")

    monkeypatch.setattr(event_delete.os, "fdopen", FailingOutput)
    with pytest.raises(OSError, match="copy failed"):
        event_delete._copy_migration(
            {
                "source_path": str(source),
                "destination_path": str(destination),
                "destination_reused": False,
            },
            expected,
        )
    assert source.read_bytes() == b"audio"
    assert not destination.exists()
    assert not list(destination.parent.glob(".syncbox-migrate-*"))


def test_copy_removes_destination_when_post_publish_fsync_fails(
    tmp_path, monkeypatch
):
    source = tmp_path / "staging" / "Track.mp3"
    destination = tmp_path / "Collection" / source.name
    source.parent.mkdir()
    source.write_bytes(b"audio")
    expected = {"content_id": "10", **event_delete._file_state(source)}
    original_fsync = event_delete._fsync_directory
    calls = 0

    def fail_once(directory):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise OSError("fsync failed")
        return original_fsync(directory)

    monkeypatch.setattr(event_delete, "_fsync_directory", fail_once)
    with pytest.raises(OSError, match="fsync failed"):
        event_delete._copy_migration(
            {
                "source_path": str(source),
                "destination_path": str(destination),
                "destination_reused": False,
            },
            expected,
        )
    assert source.is_file()
    assert not destination.exists()


def test_hard_link_fallback_removes_destination_if_temp_unlink_fails(
    tmp_path, monkeypatch
):
    source = tmp_path / "temp"
    destination = tmp_path / "destination"
    source.write_bytes(b"audio")
    monkeypatch.setattr(event_delete.ctypes, "CDLL", lambda *args, **kwargs: SimpleNamespace())
    original_unlink = Path.unlink
    failed = False

    def fail_source_once(path, *args, **kwargs):
        nonlocal failed
        if path == source and not failed:
            failed = True
            raise OSError("temp unlink failed")
        return original_unlink(path, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", fail_source_once)
    with pytest.raises(OSError, match="temp unlink failed"):
        event_delete._rename_exclusive(source, destination)
    assert source.is_file()
    assert not destination.exists()


def test_execution_rejects_any_plan_change_before_cleanup(conn, tmp_path, monkeypatch):
    event = create_event(conn, tmp_path / "storage", "Exact")
    staged = Path(event["staging_dir"]) / "track.mp3"
    staged.write_bytes(b"audio")
    fresh = _plan(event, staged)
    submitted = {**fresh, "event_name": "tampered"}
    monkeypatch.setattr(event_delete, "read_plan", lambda *args: fresh)

    with pytest.raises(StaleSnapshotError):
        event_delete.delete_event(
            conn,
            tmp_path / "master.db",
            tmp_path / "backups",
            FakeCache(),
            tmp_path / "storage",
            event,
            dry_run=False,
            plan=submitted,
        )
    assert staged.is_file()
    assert conn.execute("SELECT 1 FROM events WHERE id = ?", (event["id"],)).fetchone()


def test_preview_refuses_a_mytag_shared_by_two_app_events(conn, tmp_path):
    first = create_event(conn, tmp_path / "storage", "Shared Event")
    second = create_event(conn, tmp_path / "storage", "Other Event")
    # Legacy databases can still contain shared tags.
    conn.execute("UPDATE events SET default_tag = 'Shared Event' WHERE id = ?", (second["id"],))
    with pytest.raises(event_delete.EventMigrationError, match="shared"):
        event_delete.delete_event(
            conn,
            tmp_path / "master.db",
            tmp_path / "backups",
            FakeCache(),
            tmp_path / "storage",
            first,
            dry_run=True,
        )


def test_database_free_plan_cleans_only_displayed_files(conn, tmp_path, monkeypatch):
    event = create_event(conn, tmp_path / "storage", "Cleanup")
    staged = Path(event["staging_dir"]) / "track.mp3"
    staged.write_bytes(b"audio")
    plan = _plan(event, staged)
    monkeypatch.setattr(event_delete, "read_plan", lambda *args: plan)
    seen = []

    def remove(path, *, consent_to_permanent_delete=False):
        seen.append((str(path), consent_to_permanent_delete))
        Path(path).unlink()
        return "trashed"

    monkeypatch.setattr(event_delete, "delete_file", remove)
    result = event_delete.delete_event(
        conn,
        tmp_path / "master.db",
        tmp_path / "backups",
        FakeCache(),
        tmp_path / "storage",
        event,
        dry_run=False,
        plan=plan,
        consent_to_permanent_delete=True,
    )
    assert result["deleted_event"] is True
    assert seen == [(str(staged), True)]
    assert conn.execute("SELECT 1 FROM events WHERE id = ?", (event["id"],)).fetchone() is None


def test_postcommit_cleanup_retries_without_reapplying_database(
    conn, tmp_path, monkeypatch
):
    event = create_event(conn, tmp_path / "storage", "Retry")
    staged = Path(event["staging_dir"]) / "track.mp3"
    staged.write_bytes(b"audio")
    plan = _plan(event, staged)
    conn.execute(
        "UPDATE events SET delete_plan = ?, delete_committed = 1 WHERE id = ?",
        (json.dumps(plan), event["id"]),
    )
    event = dict(conn.execute("SELECT * FROM events WHERE id = ?", (event["id"],)).fetchone())
    monkeypatch.setattr(event_delete, "_db_plan_committed", lambda *args: True)

    def remove(path, *, consent_to_permanent_delete=False):
        if not consent_to_permanent_delete:
            raise PermanentDeleteConsentRequired(Path(path), OSError("no trash"))
        Path(path).unlink()
        return "deleted_permanently"

    monkeypatch.setattr(event_delete, "delete_file", remove)
    with pytest.raises(PermanentDeleteConsentRequired):
        event_delete.delete_event(
            conn,
            tmp_path / "master.db",
            tmp_path / "backups",
            FakeCache(),
            tmp_path / "storage",
            event,
            dry_run=False,
            plan=plan,
        )
    assert staged.is_file()
    event = dict(conn.execute("SELECT * FROM events WHERE id = ?", (event["id"],)).fetchone())
    result = event_delete.delete_event(
        conn,
        tmp_path / "master.db",
        tmp_path / "backups",
        FakeCache(),
        tmp_path / "storage",
        event,
        dry_run=False,
        plan=plan,
        consent_to_permanent_delete=True,
    )
    assert result["cleanup_only"] is True
    assert not staged.exists()


def test_postcommit_cleanup_rejects_replaced_staging_file(
    conn, tmp_path, monkeypatch
):
    event = create_event(conn, tmp_path / "storage", "Replaced")
    staged = Path(event["staging_dir"]) / "track.mp3"
    staged.write_bytes(b"first")
    plan = _plan(event, staged)
    conn.execute(
        "UPDATE events SET delete_plan = ?, delete_committed = 1 WHERE id = ?",
        (json.dumps(plan), event["id"]),
    )
    staged.write_bytes(b"other")
    monkeypatch.setattr(event_delete, "_db_plan_committed", lambda *args: True)

    with pytest.raises(event_delete.EventCleanupError, match="changed"):
        event_delete.delete_event(
            conn,
            tmp_path / "master.db",
            tmp_path / "backups",
            FakeCache(),
            tmp_path / "storage",
            event,
            dry_run=False,
            plan=plan,
        )
    assert staged.read_bytes() == b"other"
    assert conn.execute("SELECT 1 FROM events WHERE id = ?", (event["id"],)).fetchone()


def test_cleanup_retry_requires_rekordbox_guard(conn, tmp_path, monkeypatch):
    event = create_event(conn, tmp_path / "storage", "Guarded retry")
    staged = Path(event["staging_dir"]) / "track.mp3"
    staged.write_bytes(b"audio")
    plan = _plan(event, staged)
    plan["tag_id"] = "42"
    conn.execute(
        "UPDATE events SET delete_plan = ?, delete_committed = 1 WHERE id = ?",
        (json.dumps(plan), event["id"]),
    )
    monkeypatch.setattr(event_delete, "_db_plan_committed", lambda *args: True)
    monkeypatch.setattr(
        event_delete,
        "assert_mutation_ready",
        lambda *args: (_ for _ in ()).throw(RuntimeError("Rekordbox is running")),
    )
    monkeypatch.setattr(
        event_delete,
        "delete_file",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            AssertionError("guard must run before cleanup")
        ),
    )

    with pytest.raises(RuntimeError, match="running"):
        event_delete.delete_event(
            conn,
            tmp_path / "master.db",
            tmp_path / "backups",
            FakeCache(),
            tmp_path / "storage",
            event,
            dry_run=False,
            plan=plan,
        )
    assert staged.is_file()
    assert conn.execute("SELECT 1 FROM events WHERE id = ?", (event["id"],)).fetchone()


def test_postcommit_cleanup_keeps_source_when_destination_is_lost(
    conn, tmp_path, monkeypatch
):
    event = create_event(conn, tmp_path / "storage", "Lost destination")
    source = Path(event["staging_dir"]) / "track.mp3"
    source.write_bytes(b"audio")
    destination = tmp_path / "storage" / "rekordbox" / "Collection" / source.name
    plan = _plan(event, source)
    plan["tracks"] = [
        {
            "content_id": "10",
            "title": "Track",
            "artist": None,
            "source_path": str(source),
            "action": "migrate_to_collection",
            "destination_path": str(destination),
            "destination_reused": False,
        }
    ]
    plan["validation"]["sources"] = [
        {"content_id": "10", **event_delete._file_state(source, with_hash=True)}
    ]
    conn.execute(
        "UPDATE events SET delete_plan = ?, delete_committed = 1 WHERE id = ?",
        (json.dumps(plan), event["id"]),
    )
    monkeypatch.setattr(event_delete, "_db_plan_committed", lambda *args: True)
    monkeypatch.setattr(event_delete, "assert_mutation_ready", lambda *args: None)

    with pytest.raises(event_delete.EventCleanupError, match="destination"):
        event_delete.delete_event(
            conn,
            tmp_path / "master.db",
            tmp_path / "backups",
            FakeCache(),
            tmp_path / "storage",
            event,
            dry_run=False,
            plan=plan,
        )
    assert source.is_file()
    assert conn.execute("SELECT 1 FROM events WHERE id = ?", (event["id"],)).fetchone()


def _cut_before_the_commit(conn, event, plan, phase, backup=None):
    conn.execute(
        "UPDATE events SET delete_plan = ?, delete_phase = ?, delete_backup = ? WHERE id = ?",
        (json.dumps(plan), phase, backup and str(backup), event["id"]),
    )


def test_a_cut_before_the_write_is_planned_again_never_replayed(conn, tmp_path, monkeypatch):
    event = create_event(conn, tmp_path / "storage", "Planned again")
    staged = Path(event["staging_dir"]) / "track.mp3"
    staged.write_bytes(b"original")
    plan = {**_plan(event, staged), "tag_id": "42"}
    _cut_before_the_commit(conn, event, plan, "planned")
    staged.write_bytes(b"replacement")
    monkeypatch.setattr(event_delete, "_db_plan_committed", lambda *args: False)
    monkeypatch.setattr(event_delete, "assert_mutation_ready", lambda *args: None)
    monkeypatch.setattr(
        event_delete, "read_plan", lambda *args: {**_plan(event, staged), "tag_id": "42"}
    )

    def never(*args, **kwargs):
        raise AssertionError("an old plan must stop before mutate")

    monkeypatch.setattr(event_delete, "mutate", never)
    call = lambda **more: event_delete.delete_event(  # noqa: E731
        conn, tmp_path / "master.db", tmp_path / "backups", FakeCache(), tmp_path / "storage",
        event, **more)
    with pytest.raises(StaleSnapshotError, match="stale"):
        call(dry_run=False, plan=plan)
    assert staged.read_bytes() == b"replacement"
    # looked at again, it is the event as it stands now, and it can be kept
    again = call(dry_run=True)
    assert again["resume"] == "retry"
    assert again["validation"]["cleanup_files"][0]["size"] == str(len(b"replacement"))
    row = conn.execute("SELECT delete_plan, delete_phase FROM events").fetchone()
    assert tuple(row) == (None, None)


def test_opening_the_window_never_forgets_a_write_that_may_have_begun(
    conn, tmp_path, monkeypatch
):
    event = create_event(conn, tmp_path / "storage", "In doubt")
    plan = _plan(event)
    backup = tmp_path / "backup"
    _cut_before_the_commit(conn, event, plan, "mutating", backup)
    monkeypatch.setattr(event_delete, "_db_plan_committed", lambda *args: False)
    monkeypatch.setattr(event_delete, "read_plan", lambda *args: _plan(event))
    preview = event_delete.delete_event(
        conn, tmp_path / "master.db", tmp_path / "backups", FakeCache(), tmp_path / "storage",
        event)
    assert preview["resume"] == "retry"
    row = conn.execute("SELECT delete_plan, delete_phase, delete_backup FROM events").fetchone()
    assert tuple(row) == (json.dumps(plan), "mutating", str(backup))


@pytest.mark.parametrize(
    ("phase", "moved", "restored"),
    [("mutating", False, True), ("backup_ready", False, False), ("mutating", True, False)],
)
def test_analysis_files_are_restored_only_when_the_difference_is_ours(
    conn, tmp_path, monkeypatch, phase, moved, restored
):
    """Written before the commit, they outlive a cut inside the write. Once
    Rekordbox has moved on, or if the write never began, they are not ours."""
    db_path = tmp_path / "live" / "master.db"
    db_path.parent.mkdir()
    db_path.write_bytes(b"db")
    event = create_event(conn, tmp_path / "storage", "Support")
    support = db_path.parent / "share" / "PIONEER" / "ANLZ0000.DAT"
    support.parent.mkdir(parents=True)
    support.write_bytes(b"original")
    plan = _plan(event)
    plan["validation"]["support_files"] = [
        {"role": "anlz", "content_id": "10", **event_delete._file_state(support, with_hash=True)}
    ]
    backup = tmp_path / "backups" / "rekordbox-db-20260711-120000"
    backed = backup / "extra" / support.relative_to(db_path.parent)
    backed.parent.mkdir(parents=True)
    shutil.copy2(support, backed)
    support.write_bytes(b"half-written")
    monkeypatch.setattr(event_delete, "assert_mutation_ready", lambda *args: None)
    now = "moved" if moved else "1"
    monkeypatch.setattr(event_delete, "fingerprint", lambda *args: ((now, "2"),))
    event_delete._undo_partial_write(
        conn, {**event, "delete_backup": str(backup), "delete_phase": phase}, plan, db_path)
    assert support.read_bytes() == (b"original" if restored else b"half-written")


def test_precommit_revalidates_cleanup_files_after_migration_copy(tmp_path):
    staged = tmp_path / "track.mp3"
    staged.write_bytes(b"original")
    plan = {
        "tracks": [],
        "validation": {
            "sources": [],
            "support_files": [],
            "cleanup_files": [event_delete._file_state(staged, with_hash=True)],
        },
    }
    staged.write_bytes(b"replacement")
    with pytest.raises(StaleSnapshotError, match="file state changed"):
        event_delete._verify_precommit_files(plan)


def test_app_state_failure_after_rekordbox_commit_never_rolls_back_files(
    conn, tmp_path, monkeypatch
):
    event = create_event(conn, tmp_path / "storage", "Journal failure")
    staged = Path(event["staging_dir"]) / "track.mp3"
    staged.write_bytes(b"audio")
    plan = _plan(event, staged)
    plan["tag_id"] = "42"
    plan["event_mytag"] = {"tag_id": "42", "name": event["default_tag"]}
    monkeypatch.setattr(event_delete, "read_plan", lambda *args: plan)
    monkeypatch.setattr(event_delete, "_db_plan_committed", lambda *args: True)
    monkeypatch.setattr(event_delete, "_execute_rekordbox_plan", lambda *args: None)
    monkeypatch.setattr(event_delete, "assert_mutation_ready", lambda *args: None)

    @contextmanager
    def committed_mutate(*args, **kwargs):
        yield object()

    monkeypatch.setattr(event_delete, "mutate", committed_mutate)

    class FailCommitStateOnce:
        def __init__(self, connection):
            self.connection = connection
            self.failed = False

        def execute(self, sql, params=()):
            if sql.startswith("UPDATE events SET delete_committed = 1") and not self.failed:
                self.failed = True
                raise sqlite3.OperationalError("app DB write failed")
            return self.connection.execute(sql, params)

    cache = FakeCache()
    with pytest.raises(event_delete.EventCleanupError, match="could not record"):
        event_delete.delete_event(
            FailCommitStateOnce(conn),
            tmp_path / "master.db",
            tmp_path / "backups",
            cache,
            tmp_path / "storage",
            event,
            dry_run=False,
            plan=plan,
        )
    assert staged.is_file()
    stored_event = dict(
        conn.execute("SELECT * FROM events WHERE id = ?", (event["id"],)).fetchone()
    )
    assert stored_event["delete_plan"] is not None
    assert stored_event["delete_committed"] == 0
    assert cache.invalidated == 1

    def remove(path, *, consent_to_permanent_delete=False):
        Path(path).unlink()
        return "trashed"

    monkeypatch.setattr(event_delete, "delete_file", remove)
    result = event_delete.delete_event(
        conn,
        tmp_path / "master.db",
        tmp_path / "backups",
        cache,
        tmp_path / "storage",
        stored_event,
        dry_run=False,
        plan=plan,
    )
    assert result["cleanup_only"] is True
    assert not staged.exists()


def test_mutation_failure_restores_anlz_removes_destination_and_keeps_event(
    conn, tmp_path, monkeypatch
):
    db_path = tmp_path / "live" / "master.db"
    db_path.parent.mkdir()
    db_path.write_bytes(b"db")
    event = create_event(conn, tmp_path / "storage", "Rollback")
    source = Path(event["staging_dir"]) / "retained.mp3"
    source.write_bytes(b"audio")
    destination = tmp_path / "storage" / "rekordbox" / "Collection" / source.name
    anlz = db_path.parent / "share" / "PIONEER" / "ANLZ0000.DAT"
    anlz.parent.mkdir(parents=True)
    anlz.write_bytes(b"original-anlz")
    plan = _plan(event, source)
    plan["tag_id"] = "42"
    plan["event_mytag"] = {"tag_id": "42", "name": event["default_tag"]}
    plan["tracks"] = [
        {
            "content_id": "10",
            "title": "Retained",
            "artist": "Artist",
            "source_path": str(source),
            "ownership": "app_managed",
            "retaining_mytags": ["Energy"],
            "action": "migrate_to_collection",
            "destination_path": str(destination),
            "destination_reused": False,
            "anlz_update_required": True,
        }
    ]
    plan["validation"]["sources"] = [
        {"content_id": "10", **event_delete._file_state(source)}
    ]
    plan["validation"]["active_mytags"] = [
        {"content_id": "10", "tag_ids": ["88"], "tag_names": ["Energy"]}
    ]
    plan["validation"]["support_files"] = [
        {"role": "anlz", "content_id": "10", **event_delete._file_state(anlz, with_hash=True)}
    ]
    monkeypatch.setattr(event_delete, "read_plan", lambda *args: plan)
    backup_dir = tmp_path / "backups" / "rekordbox-db-20260711-120000"
    backed_anlz = backup_dir / "extra" / anlz.relative_to(db_path.parent)
    backed_anlz.parent.mkdir(parents=True)
    shutil.copy2(anlz, backed_anlz)

    @contextmanager
    def failing_mutate(*args, backup_observer=None, **kwargs):
        backup_observer(backup_dir)
        yield object()

    def fail_write(*args):
        anlz.write_bytes(b"corrupt-anlz")
        raise RuntimeError("database commit failed")

    monkeypatch.setattr(event_delete, "mutate", failing_mutate)
    monkeypatch.setattr(event_delete, "_execute_rekordbox_plan", fail_write)
    monkeypatch.setattr(event_delete, "_db_plan_committed", lambda *args: False)
    monkeypatch.setattr(event_delete, "assert_mutation_ready", lambda *args: None)
    with pytest.raises(RuntimeError, match="commit failed"):
        event_delete.delete_event(
            conn,
            db_path,
            tmp_path / "backups",
            FakeCache(),
            tmp_path / "storage",
            event,
            dry_run=False,
            plan=plan,
        )
    assert anlz.read_bytes() == b"original-anlz"
    assert source.is_file()
    assert not destination.exists()
    row = conn.execute("SELECT * FROM events WHERE id = ?", (event["id"],)).fetchone()
    assert row is not None and row["delete_plan"] is None


def test_missing_retained_source_blocks_deletion_from_the_preview(
    conn, tmp_path, monkeypatch
):
    """Review P2 (PR #31): a retained track whose source is ALREADY missing at
    preview time must surface as an unresolved blocker with resolution
    options — not fail later inside _copy_migration."""
    event = create_event(conn, tmp_path / "storage", "Blocked")
    gone = Path(event["staging_dir"]) / "gone.mp3"
    collection = tmp_path / "storage" / "rekordbox" / "Collection"
    plan = _plan(event)
    plan["tracks"] = [
        {
            "content_id": "42",
            "title": "Gone",
            "artist": "Artist",
            "source_path": str(gone),
            "ownership": "app_managed",
            "retaining_mytags": ["Other"],
            "action": "migrate_to_collection",
            "destination_path": str(collection / "gone.mp3"),
            "destination_reused": False,
            "anlz_update_required": False,
        }
    ]
    plan["validation"]["sources"] = [
        {"content_id": "42", "path": str(gone), "exists": False}
    ]
    monkeypatch.setattr(event_delete, "read_plan", lambda *args: plan)

    preview = event_delete.delete_event(
        conn,
        tmp_path / "master.db",
        tmp_path / "backups",
        FakeCache(),
        tmp_path / "storage",
        event,
        dry_run=True,
    )

    kinds = [issue["kind"] for issue in preview["unresolved"]]
    assert kinds == ["missing_retained_source"]
    assert preview["unresolved"][0]["resolution_options"]

    # Execution with that exact preview is refused while unresolved remain.
    with pytest.raises(ValueError, match="unresolved"):
        event_delete.delete_event(
            conn,
            tmp_path / "master.db",
            tmp_path / "backups",
            FakeCache(),
            tmp_path / "storage",
            event,
            dry_run=False,
            plan=preview,
        )
    assert conn.execute(
        "SELECT 1 FROM events WHERE id = ?", (event["id"],)
    ).fetchone()


def test_unsafe_retained_source_blocks_deletion_from_the_preview(
    conn, tmp_path, monkeypatch
):
    event = create_event(conn, tmp_path / "storage", "Unsafe")
    weird = Path(event["staging_dir"]) / "weird.mp3"
    plan = _plan(event)
    plan["tracks"] = [
        {
            "content_id": "43",
            "title": "Weird",
            "artist": "Artist",
            "source_path": str(weird),
            "ownership": "app_managed",
            "retaining_mytags": ["Other"],
            "action": "migrate_to_collection",
            "destination_path": str(
                tmp_path / "storage" / "rekordbox" / "Collection" / "weird.mp3"
            ),
            "destination_reused": False,
            "anlz_update_required": False,
        }
    ]
    plan["validation"]["sources"] = [
        {"content_id": "43", "path": str(weird), "exists": True, "kind": "unsafe"}
    ]
    monkeypatch.setattr(event_delete, "read_plan", lambda *args: plan)

    preview = event_delete.delete_event(
        conn,
        tmp_path / "master.db",
        tmp_path / "backups",
        FakeCache(),
        tmp_path / "storage",
        event,
        dry_run=True,
    )
    assert [issue["kind"] for issue in preview["unresolved"]] == [
        "unsafe_retained_source"
    ]
