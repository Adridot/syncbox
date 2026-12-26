"""Offline regression tests for restoring and replacing application data."""

import hashlib
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from syncbox import __main__, api, appdb, performances, server
from syncbox.safety import backup, process_guard
from syncbox.safety.mutate import mutate
from syncbox.settings import Settings


@pytest.fixture
def deps(tmp_path, monkeypatch):
    """Use a real SQLite app database and an opaque stand-in for master.db."""
    monkeypatch.setattr(process_guard, "is_rekordbox_running", lambda: False)
    master = tmp_path / "master.db"
    master.write_bytes(b"test database")
    path = tmp_path / "syncbox.db"
    state = api.Deps(
        appdb.open_app_db(path),
        app_db_path=path,
        data_dir=tmp_path,
        cache=Mock(),
    )
    state.settings.update(
        {"storage_root": str(tmp_path), "rekordbox_db_path": str(master)}
    )
    try:
        yield state
    finally:
        state.conn.close()


@pytest.mark.parametrize("old_version", [12, 14, 15])
def test_retrying_the_upgrade_keeps_the_latest_state(tmp_path, monkeypatch, old_version):
    """A user may roll back, edit the old database and upgrade a second time."""
    path = tmp_path / "syncbox.db"
    scripts = appdb._scripts()

    def edit_in_old_version(language):
        with monkeypatch.context() as old:
            old.setattr(appdb, "_scripts", lambda: scripts[:old_version])
            conn = appdb.open_app_db(path)
            try:
                Settings(conn).update({"language": language})
            finally:
                conn.close()

    edit_in_old_version("en")
    migrated = appdb.open_app_db(path)
    try:
        assert migrated.execute("PRAGMA user_version").fetchone()[0] == scripts[-1][0]
        columns = {row["name"] for row in migrated.execute("PRAGMA table_info(library_tracks)")}
        assert {"selected_local_path", "selected_local_sha256"} <= columns
    finally:
        migrated.close()
    first = tmp_path / f"syncbox.db.v{old_version}"
    assert first.is_file()
    # Simulate the documented downgrade by copying the old DB back.
    path.write_bytes(first.read_bytes())
    edit_in_old_version("fr")
    appdb.open_app_db(path).close()

    available = []
    for copy in tmp_path.glob(f"syncbox.db.v{old_version}*"):
        if copy.is_file() and not copy.name.endswith(".partial"):
            conn = appdb.connect(copy)
            try:
                assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
                assert conn.execute("PRAGMA user_version").fetchone()[0] == old_version
                available.append(Settings(conn).get("language"))
            finally:
                conn.close()
    assert sorted(available) == ["en", "fr"]
    latest = appdb.connect(first)
    try:
        assert Settings(latest).get("language") == "fr"
    finally:
        latest.close()


def test_failed_backup_validation_stops_before_migration(tmp_path, monkeypatch):
    scripts = appdb._scripts()
    path = tmp_path / "syncbox.db"
    with monkeypatch.context() as old:
        old.setattr(appdb, "_scripts", lambda: scripts[:12])
        appdb.open_app_db(path).close()
    monkeypatch.setattr(
        appdb, "_check_integrity", Mock(side_effect=ValueError("broken backup"))
    )
    with pytest.raises(ValueError, match="broken backup"):
        appdb.open_app_db(path)
    probe = appdb.connect(path)
    try:
        assert probe.execute("PRAGMA user_version").fetchone()[0] == 12
    finally:
        probe.close()
    assert not list(tmp_path.glob("*.partial"))
    assert not list(tmp_path.glob("syncbox.db.v*"))


def test_recovery_waits_until_rekordbox_is_closed(tmp_path, monkeypatch):
    """An interrupted restore can resume on a day when Rekordbox is open."""
    monkeypatch.setattr(process_guard, "is_rekordbox_running", lambda: True)
    target = tmp_path / "master.db"
    staged = tmp_path / "master.db.restore-tmp"
    target.write_bytes(b"working copy")
    staged.write_bytes(b"pending restore")
    backup._write_restore_journal(
        tmp_path,
        {
            "schema": 1,
            "created_at": "2026-07-12T12:00:00",
            "source": str(tmp_path),
            "snapshot": None,
            "db_path": str(target),
            "app_db_path": None,
            "replacements": [
                {
                    "staged": str(staged),
                    "target": str(target),
                    "sha256": hashlib.sha256(staged.read_bytes()).hexdigest(),
                }
            ],
            "removals": [],
        },
    )
    try:
        backup.recover_restore(tmp_path)
    except process_guard.MutationBlockedError:
        pass
    assert target.read_bytes() == b"working copy"
    assert staged.is_file()
    assert (tmp_path / backup._RESTORE_JOURNAL).is_file()
    monkeypatch.setattr(process_guard, "is_rekordbox_running", lambda: False)
    assert backup.recover_restore(tmp_path) == "completed"
    assert target.read_bytes() == b"pending restore"


def test_restore_aborts_when_rekordbox_reopens_during_staging(deps, monkeypatch):
    saved = backup.create_backup(
        deps.db_path, deps.backups_root, retention=0, app_db_path=deps.app_db_path
    )
    Path(deps.db_path).write_bytes(b"keep live database")
    stage = backup._stage_restore

    def reopen(*args):
        prepared = stage(*args)
        monkeypatch.setattr(process_guard, "is_rekordbox_running", lambda: True)
        return prepared

    monkeypatch.setattr(backup, "_stage_restore", reopen)
    request = SimpleNamespace(path_params={"name": saved.name})
    with deps.lock, pytest.raises(process_guard.MutationBlockedError):
        api.doctor_restore(deps, request, {})
    assert Path(deps.db_path).read_bytes() == b"keep live database"
    assert not list(deps.data_dir.glob("*.restore-tmp"))
    assert not (deps.data_dir / backup._RESTORE_JOURNAL).exists()


def test_worker_claims_jobs_from_the_restored_database(deps, monkeypatch):
    """Run exactly one worker iteration, with no background thread or network."""
    deps.settings.update({"language": "en"})
    saved = backup.create_backup(
        deps.db_path, deps.backups_root, retention=0, app_db_path=deps.app_db_path
    )
    deps.settings.update({"language": "fr"})
    worker = api.AcquisitionWorker(deps)
    worker._conn = worker._connect()
    deps.acquisition_worker = worker
    request = SimpleNamespace(path_params={"name": saved.name})
    try:
        with deps.lock:
            api.doctor_restore(deps, request, {})
            assert deps.settings.get("language") == "en"
            cursor = deps.conn.execute(
                "INSERT INTO acquisition_jobs (scope, ref, title, status) "
                "VALUES ('library', '1', 'Only after restore', 'queued')"
            )
        # Exercise the actual generation check, claim and dispatch code.
        # Limit the loop to one pass even when claiming the job fails.
        monkeypatch.setattr(worker._stop, "is_set", Mock(side_effect=[False, True]))
        monkeypatch.setattr(worker._stop, "wait", Mock())
        dispatch = Mock()
        monkeypatch.setattr(api, "_run_acquisition_job", dispatch)
        worker._run()
        assert dispatch.call_count == 1, "The worker missed a newly queued job"
        assert dispatch.call_args.args[1] == cursor.lastrowid
        assert Settings(worker._conn).get("language") == "en"
    finally:
        if worker._conn is not None:
            worker._conn.close()


def test_failed_mutation_does_not_prune_existing_history(deps, monkeypatch):
    """An error before opening the database cannot consume existing backups."""
    start = datetime(2026, 7, 1, 1)
    times = [
        (start + timedelta(hours=i)).strftime("%Y%m%d-%H%M%S") for i in range(47)
    ]
    stamps = iter([*times, "20261221-120000"])
    monkeypatch.setattr(backup, "_timestamp", lambda: next(stamps))
    history = [
        backup.create_backup(deps.db_path, deps.backups_root, retention=0)
        for _ in times
    ]
    with pytest.raises(RuntimeError, match="simulated open failure"), mutate(
        deps.db_path,
        deps.backups_root,
        retention=20,
        open_db=Mock(side_effect=RuntimeError("simulated open failure")),
    ):
        pytest.fail("The mutation body must be unreachable")
    lost = [copy.name for copy in history if not copy.exists()]
    assert not lost, f"Deleted {len(lost)} previous backups before opening the DB"


def test_inventory_checks_the_digest_even_when_size_matches(deps):
    saved = backup.create_backup(
        deps.db_path, deps.backups_root, retention=0, app_db_path=deps.app_db_path
    )
    (saved / "master.db").write_bytes(b"X" * Path(deps.db_path).stat().st_size)
    assert api.doctor_backups(deps, None, {})["backups"][0]["verification"] == "unchecked"
    item = next(
        entry for entry in backup.list_backups(deps.backups_root)
        if entry["name"] == saved.name
    )
    with pytest.raises(ValueError, match="failed verification"):
        backup.restore_backup(saved.name, deps.backups_root, deps.db_path)
    assert item["verified"] is False
    assert item["verification"] == "invalid"


def test_second_instance_never_enters_recovery_or_migration(monkeypatch):
    compose = Mock()
    monkeypatch.setattr(__main__, "compose", compose)
    monkeypatch.setattr(
        server,
        "bind_api_socket",
        Mock(side_effect=server.PortInUseError(server.HOST, server.PORT)),
    )
    assert __main__.main([]) == 1
    compose.assert_not_called()


def test_startup_releases_instance_on_blocked_recovery(monkeypatch):
    socket = Mock()
    monkeypatch.setattr(server, "bind_api_socket", Mock(return_value=socket))
    monkeypatch.setattr(
        __main__, "compose", Mock(side_effect=process_guard.MutationBlockedError())
    )
    assert __main__.main([]) == 1
    socket.close.assert_called_once_with()


def test_a_failed_start_leaves_its_cause_in_the_log(monkeypatch, caplog):
    monkeypatch.setattr(server, "bind_api_socket", Mock())
    monkeypatch.setattr(__main__, "compose", Mock(side_effect=RuntimeError("schema 21 is newer")))
    assert __main__.main([]) == 1
    assert "schema 21 is newer" in caplog.text


@pytest.mark.parametrize("operation", ["restore", "import"])
@pytest.mark.parametrize("running_row", [True, False])
def test_database_swap_refuses_active_downloads(deps, operation, running_row):
    if running_row:
        deps.conn.execute(
            "INSERT INTO acquisition_jobs (scope, ref, title, status) "
            "VALUES ('library', '1', 'Active', 'running')"
        )
    else:
        # Disconnect can remove a queue row while a download is active.
        deps.acquisition_worker = api.AcquisitionWorker(deps)
        deps.acquisition_worker.active = True
    original = deps.conn
    request = SimpleNamespace(path_params={"name": "unreached"})
    with deps.lock, pytest.raises(api.ConflictError, match="acquisition_active"):
        if operation == "restore":
            api.doctor_restore(deps, request, {})
        else:
            exported = appdb.export_data(deps.conn, deps.data_dir / "exported.db")
            body = {"path": str(exported)}
            body["sha256"] = api.data_inspect(deps, None, body)["sha256"]
            api.data_import(deps, request, body)
    assert deps.db_generation == 0
    assert deps.conn is original
    assert original.execute("SELECT 1").fetchone()[0] == 1


@pytest.mark.parametrize("operation", ["restore", "import"])
def test_swap_closes_handles_before_publication_and_starts_no_old_download(
    deps, monkeypatch, operation
):
    """Both imports and restores may include a claim from a previous run. Started
    again, it could relink the file that this very restore had put back."""
    deps.conn.execute(
        "INSERT INTO acquisition_jobs (scope, ref, title, status, claimed_by) "
        "VALUES ('library', '1', 'Interrupted', 'running', 'old-owner')"
    )
    if operation == "restore":
        saved = backup.create_backup(
            deps.db_path, deps.backups_root, retention=0, app_db_path=deps.app_db_path
        )
    else:
        saved = appdb.export_data(deps.conn, deps.data_dir / "export.db")
    deps.conn.execute("DELETE FROM acquisition_jobs")
    acq = deps.acquisition_worker = api.AcquisitionWorker(deps)
    link = deps.link_import_worker = api.LinkImportWorker(deps)
    acq._conn, link._conn = acq._connect(), link._connect()
    before = [deps.conn, acq._conn, link._conn]
    generation = deps.db_generation
    published = []
    performances._ingested["m.db"] = "read into the database that goes"
    real_replace = appdb.os.replace

    def replace(src, dst):
        if Path(dst) == deps.app_db_path:
            for connection in before:
                with pytest.raises(sqlite3.ProgrammingError, match="closed"):
                    connection.execute("SELECT 1")
            published.append(dst)
        return real_replace(src, dst)

    monkeypatch.setattr(appdb.os, "replace", replace)
    try:
        with deps.lock:
            if operation == "restore":
                request = SimpleNamespace(path_params={"name": saved.name})
                api.doctor_restore(deps, request, {})
            else:
                body = {"path": str(saved)}
                body["sha256"] = api.data_inspect(deps, None, body)["sha256"]
                api.data_import(deps, None, body)
            assert published == [deps.app_db_path]
            assert performances._ingested == {}  # the sets are read again
            assert link._cancelled({"id": "stale"}, generation)
            acq._reconnect()
            link._reconnect()
            assert link._generation == acq._generation == deps.db_generation
            assert link._conn.execute("SELECT 1").fetchone()[0] == 1
            row = deps.conn.execute(
                "SELECT status FROM acquisition_jobs"
            ).fetchone()
            assert row["status"] == "failed" and acq._claim() is None
    finally:
        acq.stop()
        link.stop()


def test_invalid_restore_keeps_both_live_databases(deps):
    saved = backup.create_backup(
        deps.db_path, deps.backups_root, retention=0, app_db_path=deps.app_db_path
    )
    incoming = appdb.connect(saved / "syncbox" / "syncbox.db")
    incoming.execute("PRAGMA user_version = 9999")
    incoming.close()
    backup._write_manifest(saved, reason="future_release")
    deps.settings.update({"language": "fr"})
    Path(deps.db_path).write_bytes(b"current")
    request = SimpleNamespace(path_params={"name": saved.name})
    with deps.lock, pytest.raises(ValueError, match="backup_newer"):
        api.doctor_restore(deps, request, {})
    assert deps.settings.get("language") == "fr"
    assert Path(deps.db_path).read_bytes() == b"current"


@pytest.mark.parametrize("step", ["open", "body", "commit", "invalidate", "close", "ok"])
def test_rotation_only_runs_after_clean_completion(deps, monkeypatch, step):
    """Use one occupied hour so the previous backup is eligible for pruning."""
    monkeypatch.setattr(backup, "_timestamp", lambda: "20260701-150000")
    previous = backup.create_backup(deps.db_path, deps.backups_root, retention=0)
    handle = Mock()

    def check(at):
        assert previous.is_dir()
        if step == at:
            raise OSError(at)

    def open_db(_):
        check("open")
        return handle

    handle.commit.side_effect = lambda: check("commit")
    handle.close.side_effect = lambda: check("close")

    def perform():
        with mutate(
            deps.db_path,
            deps.backups_root,
            retention=1,
            open_db=open_db,
            invalidate_cache=lambda: check("invalidate"),
        ):
            check("body")

    if step in ("ok", "close"):
        perform()
    else:
        with pytest.raises(OSError, match=step):
            perform()
    assert previous.exists() == (step != "ok")
    if step in ("close", "invalidate", "ok"):
        handle.rollback.assert_not_called()


def test_pinned_observer_defers_rotation_until_cleanup_finishes(deps, monkeypatch):
    monkeypatch.setattr(backup, "_timestamp", lambda: "20260701-150000")
    previous = backup.create_backup(deps.db_path, deps.backups_root, retention=0)
    pinned = []

    def observe(path):
        backup.pin_backup(path)
        pinned.append(path)

    def write(observer):
        with mutate(
            deps.db_path,
            deps.backups_root,
            retention=1,
            open_db=Mock(),
            backup_observer=observer,
        ):
            pass

    write(observe)
    assert previous.exists() and pinned[0].exists()
    write(None)
    assert not previous.exists() and pinned[0].exists()
    backup.unpin_backup(pinned[0])
    write(None)
    assert not pinned[0].exists()


def test_rotation_failure_does_not_invalidate_a_durable_commit(deps, monkeypatch, caplog):
    monkeypatch.setattr(backup, "_timestamp", lambda: "20260701-150000")
    previous = backup.create_backup(deps.db_path, deps.backups_root, retention=0)
    handle = Mock()
    with monkeypatch.context() as blocked:
        blocked.setattr(backup.shutil, "rmtree", Mock(side_effect=OSError("read only")))
        with mutate(
            deps.db_path, deps.backups_root, retention=1, open_db=lambda _: handle
        ):
            pass
    assert previous.exists()
    assert "Backup rotation failed after commit" in caplog.text
    handle.commit.assert_called_once_with()
    handle.rollback.assert_not_called()


def test_http_inventory_defers_hashes_and_distinguishes_invalid_metadata(
    deps, monkeypatch
):
    saved = backup.create_backup(
        deps.db_path, deps.backups_root, retention=0, app_db_path=deps.app_db_path
    )
    monkeypatch.setattr(backup, "_sha256", Mock(side_effect=AssertionError("unexpected read")))
    item = api.doctor_backups(deps, None, {})["backups"][0]
    assert item["coherent"] and not item["verified"]
    assert item["verification"] == "unchecked"
    (saved / "manifest.json").write_text("[]")
    item = api.doctor_backups(deps, None, {})["backups"][0]
    assert not item["coherent"] and not item["verified"]
    assert item["verification"] == "invalid"


@pytest.mark.parametrize("fail", [False, True])
def test_rotation_waits_for_the_syncbox_commit(deps, monkeypatch, fail):
    from syncbox.safety.mutate import BackupRotation

    monkeypatch.setattr(backup, "_timestamp", lambda: "20260701-150000")
    previous = backup.create_backup(deps.db_path, deps.backups_root, retention=0)
    rotation = BackupRotation()
    with mutate(deps.db_path, deps.backups_root, retention=1,
                open_db=lambda _: Mock(), rotation=rotation):
        pass
    assert previous.exists()
    if not fail:
        rotation.finish()
    assert previous.exists() == fail


@pytest.mark.parametrize("endpoint", [api.data_export, api.settings_export])
def test_exports_preserve_the_old_copy_on_failure(deps, monkeypatch, endpoint):
    dest = deps.data_dir / "previous"
    dest.write_bytes(b"prior snapshot")
    monkeypatch.setattr(appdb, "_fsync_file", Mock(side_effect=OSError("disk full")))
    with pytest.raises(OSError, match="disk full"):
        endpoint(deps, None, {"path": str(dest), "overwrite": True})
    assert dest.read_bytes() == b"prior snapshot"
    assert not list(deps.data_dir.glob("*.partial"))


@pytest.mark.parametrize("endpoint", [api.data_export, api.settings_export])
def test_exports_refuse_to_replace_live_or_recovery_files(deps, endpoint):
    alias = deps.data_dir / "alias"
    alias.symlink_to(deps.app_db_path)
    deps.backups_root.mkdir(parents=True)
    for path in (deps.db_path, deps.app_db_path, alias, deps.backups_root / "saved.db"):
        with pytest.raises(ValueError, match="choose a destination"):
            endpoint(deps, None, {"path": str(path), "overwrite": True})
    assert deps.conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    assert Path(deps.db_path).read_bytes() == b"test database"


def test_restore_refuses_incomplete_schema_before_touching_live_files(deps):
    saved = backup.create_backup(
        deps.db_path, deps.backups_root, retention=0, app_db_path=deps.app_db_path
    )
    incoming = appdb.connect(saved / "syncbox" / "syncbox.db")
    incoming.execute("DROP TABLE sync_runs")
    incoming.close()
    backup._write_manifest(saved, reason="schema_mismatch")
    deps.settings.update({"language": "fr"})
    Path(deps.db_path).write_bytes(b"current")
    request = SimpleNamespace(path_params={"name": saved.name})
    with deps.lock, pytest.raises(ValueError, match="backup_invalid"):
        api.doctor_restore(deps, request, {})
    assert deps.settings.get("language") == "fr"
    assert Path(deps.db_path).read_bytes() == b"current"
    assert not (deps.data_dir / "restore-journal.json").exists()


def test_export_preserves_a_file_created_while_preparing_the_snapshot(tmp_path):
    destination = tmp_path / "export.db"
    with pytest.raises(ValueError, match="already exists"), appdb.staged_export(
        destination, overwrite=False
    ) as partial:
        partial.write_bytes(b"pending")
        destination.write_bytes(b"other writer")
    assert destination.read_bytes() == b"other writer"
