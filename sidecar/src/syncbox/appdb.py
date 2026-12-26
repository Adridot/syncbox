"""Application database: plain SQLite + native PRAGMA user_version migrations
(SPEC-UNIFIED 6.8, research 08 section 2).

The app DB is cleartext SQLite (never master.db - no SQLCipher, no Rekordbox
guard in this layer). Migrations are forward-only ordered SQL scripts under
syncbox/migrations/; the seed is migration 0001, played exactly once (kills
the re-seed-at-boot bug class B4). The timestamped Rekordbox backup system is
unrelated; the safety net for this DB is VACUUM INTO: the export/import path,
and the copy an update makes before it migrates.
"""

import hashlib
import json
import logging
import os
import re
import shutil
import sqlite3
import tempfile
from contextlib import closing, contextmanager
from datetime import datetime
from importlib import resources
from pathlib import Path

class NewerSchemaError(ValueError):
    """The file was written by a later Syncbox: it is not damaged."""


# These say that the disk did not follow, nothing of the file.
_DISK_ERRORS = {
    sqlite3.SQLITE_BUSY,
    sqlite3.SQLITE_CANTOPEN,
    sqlite3.SQLITE_FULL,
    sqlite3.SQLITE_IOERR,
    sqlite3.SQLITE_LOCKED,
    sqlite3.SQLITE_NOMEM,
}


@contextmanager
def _judging(verdict: str):
    """A failure to read a database condemns it, unless the disk is at fault."""
    try:
        yield
    except sqlite3.DatabaseError as exc:
        if (getattr(exc, "sqlite_errorcode", None) or 0) & 0xFF in _DISK_ERRORS:
            raise OSError(f"the database could not be read: {exc}") from exc
        raise ValueError(verdict) from exc


log = logging.getLogger(__name__)
_SCRIPT_NAME = re.compile(r"^(\d{4})_[a-z0-9_]+\.sql$")


def connect(db_path) -> sqlite3.Connection:
    """Open the app DB in autocommit mode - transactions are driven manually.

    isolation_level=None is load-bearing: migrations issue explicit
    BEGIN/COMMIT, and cpython#112441 makes the implicit-transaction modes
    (legacy isolation levels, autocommit=False) fight explicit transaction
    control. Never combine this connection with executescript().
    """
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    # check_same_thread=False: the HTTP layer (api.py) runs every handler in
    # a worker thread, all serialized behind one lock (api.Deps.lock), so the
    # connection is never used concurrently - only handed between threads,
    # which the default same-thread check would wrongly reject.
    conn = sqlite3.connect(db_path, isolation_level=None, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def _scripts() -> list[tuple[int, str, str]]:
    """Ordered migration scripts [(version, name, sql)], numbering validated."""
    pkg = resources.files("syncbox.migrations")
    found = []
    for entry in pkg.iterdir():
        match = _SCRIPT_NAME.match(entry.name)
        if match:
            found.append((int(match.group(1)), entry.name, entry.read_text()))
    found.sort()
    for position, (version, name, _) in enumerate(found, start=1):
        if version != position:
            raise RuntimeError(
                f"migration numbering broken at {name!r}: expected {position:04d}"
            )
    return found


def _statements(sql: str):
    """Split a script into executable statements via sqlite3.complete_statement.

    Correct for strings/comments without a SQL parser dependency; each
    statement in a migration must end with ';'. A trailing comment-only tail
    is ignored.
    """
    buf = ""
    for line in sql.splitlines(keepends=True):
        buf += line
        if sqlite3.complete_statement(buf):
            stmt = buf.strip()
            if stmt:
                yield stmt
            buf = ""
    tail = buf.strip()
    if tail and not all(
        part.lstrip().startswith("--") for part in tail.splitlines() if part.strip()
    ):
        raise ValueError(f"migration ends with an unterminated statement: {tail[:80]!r}")


def migrate(conn: sqlite3.Connection) -> int:
    """Apply every migration above PRAGMA user_version; return the new version.

    Each script runs in ONE explicit transaction (BEGIN ... PRAGMA
    user_version = n ... COMMIT, rollback on failure), so a migration is
    all-or-nothing and the version bump commits atomically with its DDL.
    """
    scripts = _scripts()
    current = conn.execute("PRAGMA user_version").fetchone()[0]
    latest = scripts[-1][0] if scripts else 0
    if current > latest:
        raise RuntimeError(
            f"database schema version {current} is newer than supported {latest}"
        )
    version = current
    for version_n, _name, sql in scripts[current:]:
        conn.execute("BEGIN")
        try:
            for stmt in _statements(sql):
                conn.execute(stmt)
            # PRAGMA takes no bound parameter; version_n comes from the
            # validated 4-digit filename, never user input.
            conn.execute(f"PRAGMA user_version = {int(version_n)}")
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            raise
        version = version_n
    return version


def open_app_db(db_path) -> sqlite3.Connection:
    """Connect and migrate - the single entry point the service uses.

    An update first leaves a copy of the database as it was (syncbox.db.v12):
    the older application refuses the new schema, this copy is the way back.
    """
    conn = connect(db_path)
    try:
        current = conn.execute("PRAGMA user_version").fetchone()[0]
        copy = Path(f"{db_path}.v{current}")
        latest = _scripts()[-1][0]
        if 0 < current < latest:
            _save_before_upgrade(conn, copy, current)
        migrate(conn)
        if 0 < current < latest:
            log.info("database upgraded from v%d to v%d, the old one is in %s",
                     current, latest, copy.name)
        return conn
    except BaseException:
        conn.close()
        raise


def _save_before_upgrade(conn: sqlite3.Connection, copy: Path, version: int) -> None:
    """Keep the latest rollback point at .vN, preserving earlier upgrades."""
    fd, filename = tempfile.mkstemp(
        dir=copy.parent, prefix=f".{copy.name}-", suffix=".partial"
    )
    os.close(fd)
    partial = Path(filename)
    try:
        export_data(conn, partial)
        probe = sqlite3.connect(f"{partial.as_uri()}?mode=ro", uri=True)
        try:
            _check_integrity(probe)
            if probe.execute("PRAGMA user_version").fetchone()[0] != version:
                raise ValueError("Unexpected schema version in the pre-upgrade backup")
        finally:
            probe.close()
        _fsync_file(partial)
        if copy.exists():
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
            copy.rename(copy.with_name(f"{copy.name}.{stamp}"))
        partial.replace(copy)
        _fsync_directory(copy.parent)
    finally:
        partial.unlink(missing_ok=True)


@contextmanager
def staged_export(destination: Path, *, overwrite: bool):
    """Replace a previous export only after its complete successor is durable."""
    if destination.exists() and not overwrite:
        raise ValueError(f"file already exists: {destination}")
    fd, filename = tempfile.mkstemp(
        dir=destination.parent, prefix=f".{destination.name}-", suffix=".partial"
    )
    os.close(fd)
    partial = Path(filename)
    try:
        yield partial
        _fsync_file(partial)
        if not overwrite:
            # Reserve the name exclusively even on volumes without hard links.
            try:
                destination.touch(mode=0o600, exist_ok=False)
            except FileExistsError as exc:
                raise ValueError(f"file already exists: {destination}") from exc
        try:
            partial.replace(destination)
        except OSError:
            if not overwrite:
                destination.unlink(missing_ok=True)
            raise
        _fsync_directory(destination.parent)
    finally:
        partial.unlink(missing_ok=True)


def export_data(conn: sqlite3.Connection, dest) -> Path:
    """All-data export: VACUUM INTO writes ONE coherent snapshot file
    (SPEC-UNIFIED 5.10). Fails if dest already exists (VACUUM INTO refuses
    to overwrite - by design, no silent clobber)."""
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    conn.execute("VACUUM INTO ?", (str(dest),))
    return dest


def adopt(path: Path, settings: dict) -> None:
    """Ready a database of another moment, of any version, before it is used:
    ``settings`` hold over its own, and none of its downloads starts again. The
    user did not ask for one now, and it could redo what was just undone."""
    with closing(connect(path)) as conn:
        conn.execute("BEGIN")
        conn.executemany(
            "INSERT INTO settings (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            [(key, json.dumps(value)) for key, value in settings.items()],
        )
        if conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'acquisition_jobs'").fetchone():
            conn.execute(
                "UPDATE acquisition_jobs SET status = 'failed', error = 'download_restored' "
                "WHERE status IN ('queued', 'running')"
            )
        conn.execute("COMMIT")


@contextmanager
def staged_import(db_path, source):
    """Check and migrate one private copy on the destination filesystem.

    The digest identifies the original export, before migration changes any
    bytes. Neither inspection nor publication reopens the user-selected path.
    """
    db_path = Path(db_path)
    source = Path(source).resolve(strict=True)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    if db_path.exists() and source.samefile(db_path):
        raise ValueError("import source is the live Syncbox database")

    with tempfile.TemporaryDirectory(prefix=f".{db_path.name}.import-", dir=db_path.parent) as tmp:
        staged = Path(tmp) / db_path.name
        staged.touch(mode=0o600)
        shutil.copyfile(source, staged)
        with staged.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        validate_import_source(staged)
        with _judging("not a valid Syncbox data export"):
            _prepare_import(staged)
        yield staged, digest


def publish_import(db_path: Path, staged: Path, *, settings) -> Path | None:
    """Publish a checked staged_import with all live connections closed."""
    db_path = Path(db_path)
    adopt(staged, settings)
    _fsync_file(staged)
    backup = None
    if db_path.exists():
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        backup = db_path.with_name(f"{db_path.name}.pre-import-{stamp}")
        shutil.copy2(db_path, backup)
        _fsync_file(backup)

    os.replace(staged, db_path)
    _fsync_directory(db_path.parent)
    return backup


def import_data(db_path, source, *, settings=()) -> Path | None:
    """Import an offline database. The caller must reopen connections afterwards."""
    with staged_import(db_path, source) as (staged, _):
        return publish_import(db_path, staged, settings=dict(settings))


def validate_import_source(path: Path) -> None:
    """Reject incompatible Syncbox snapshots before importing or restoring."""
    with _judging("not a valid SQLite data export"):
        probe = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
        try:
            _check_integrity(probe)
            current = probe.execute("PRAGMA user_version").fetchone()[0]
            latest = _scripts()[-1][0]
            if current > latest:
                raise NewerSchemaError(
                    f"import schema version {current} is newer than supported {latest}"
                )
            is_syncbox = probe.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='settings'"
            ).fetchone()
            if not is_syncbox:
                raise ValueError("not a Syncbox data export")
        finally:
            probe.close()


def validate_restore_source(path: Path) -> None:
    """Rehearse the upgrade and schema check without altering the recovery point."""
    validate_import_source(path)
    with tempfile.TemporaryDirectory(prefix="syncbox-restore-") as directory:
        probe = Path(directory) / "syncbox.db"
        shutil.copyfile(path, probe)
        with _judging("the backup cannot be migrated to this version"):
            _prepare_import(probe)


def count_rows(conn: sqlite3.Connection) -> dict:
    """What a Syncbox database holds, of any version, in numbers to compare."""
    present = {
        name for (name,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
    }
    return {
        table: conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] if table in present else 0
        for table in ("events", "sources", "performances")
    }


def count_file(path: Path) -> dict:
    """The same for a file nobody writes to: immutable leaves nothing beside it."""
    uri = f"{path.resolve().as_uri()}?mode=ro&immutable=1"
    with closing(sqlite3.connect(uri, uri=True)) as probe:
        return count_rows(probe)


def _prepare_import(path: Path) -> None:
    probe = connect(path)
    canonical = connect(":memory:")
    try:
        migrate(probe)
        migrate(canonical)
        _check_integrity(probe)
        if probe.execute("PRAGMA foreign_key_check").fetchone() is not None:
            raise ValueError("import file failed foreign_key_check")
        if _schema(probe) != _schema(canonical):
            raise ValueError("import file does not have the canonical Syncbox schema")
    finally:
        probe.close()
        canonical.close()


def _check_integrity(conn: sqlite3.Connection) -> None:
    result = conn.execute("PRAGMA integrity_check").fetchone()[0]
    if result != "ok":
        raise ValueError(f"import file failed integrity_check: {result}")


def _schema(conn: sqlite3.Connection) -> list[tuple]:
    return conn.execute(
        "SELECT type, name, tbl_name, sql FROM sqlite_master "
        "WHERE name NOT LIKE 'sqlite_%' ORDER BY type, name"
    ).fetchall()


def _fsync_file(path: Path) -> None:
    with path.open("rb") as handle:
        os.fsync(handle.fileno())


def _fsync_directory(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)
