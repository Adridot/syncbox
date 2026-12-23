"""The single Rekordbox mutation path (SPEC-UNIFIED 3.1/5.1, SPEC-01 1.2,
POC 09 verdict).

Every write to master.db goes through :func:`mutate` - no escape hatch:
guard (Rekordbox closed, optional snapshot freshness) -> timestamped
backup -> open -> yield -> commit + snapshot-cache invalidation; on
exception rollback and re-raise; always close.
"""

import logging
from contextlib import contextmanager
from importlib import import_module
from pathlib import Path

from syncbox.safety.backup import create_backup, rotate_backups

log = logging.getLogger(__name__)


class StaleSnapshotError(RuntimeError):
    """master.db changed after the dry-run snapshot was taken.

    Nothing was written and no backup was created; the caller must run a
    fresh dry-run and retry (SPEC-UNIFIED 5.11 freshness guard).
    """


def _assert_mutation_ready(db_path: Path) -> None:
    # process_guard ships as its own safety module; resolving it at call time
    # keeps import order across safety modules flat and gives tests a seam
    # (sys.modules) to substitute the guard.
    import_module("syncbox.safety.process_guard").assert_mutation_ready(db_path)


def fingerprint(db_path) -> tuple:
    """Freshness fingerprint of master.db(+wal): hashable, cache-key safe.

    Components are STRINGS, not ints: the fingerprint round-trips through
    the UI as JSON, and st_mtime_ns (~19 digits) exceeds JavaScript's
    Number precision (2^53) — JSON.parse silently rounds it, the UI echoes
    the rounded value back, and every execute aborts StaleSnapshotError.
    Found live 2026-07-07; strings survive the round-trip verbatim.
    """
    db_path = Path(db_path)
    stat = db_path.stat()
    parts = ((str(stat.st_mtime_ns), str(stat.st_size)),)
    # The WAL component is included only when the file exists and is non-empty.
    # non-empty - "wal absent" == "wal empty". Measured in POC 09 (APFS +
    # sqlcipher): closing the last rw connection checkpoints and DELETES
    # master.db-wal, and a bare mode=ro open RECREATES a 0-byte wal, so a
    # literal "(mtime,size) of master.db(+wal)" fingerprint changes after
    # every read and would spuriously abort every mutate. An empty wal
    # carries no journal content; any real external write still flips the
    # master.db part (post-checkpoint) or grows the wal. Ceiling:
    # (mtime_ns, size) cannot see a same-size rewrite landing in the same
    # nanosecond; upgrade path is hashing file contents if that is ever
    # observed in practice.
    wal = db_path.with_name(db_path.name + "-wal")
    try:
        wal_stat = wal.stat()
    except FileNotFoundError:
        wal_stat = None
    if wal_stat is not None and wal_stat.st_size > 0:
        parts += ((str(wal_stat.st_mtime_ns), str(wal_stat.st_size)),)
    return parts


class BackupRotation:
    """Hold cleanup until the caller has also committed its application state."""

    def __init__(self):
        self._pending = None

    def schedule(self, root, retention, backup):
        self._pending = (Path(root), retention, backup)

    def finish(self):
        if self._pending is None:
            return
        args, self._pending = self._pending, None
        try:
            rotate_backups(*args)
        except Exception:
            # The write is durable. A cleanup error must not trigger a retry.
            log.warning("Backup rotation failed after commit", exc_info=True)


@contextmanager
def mutate(
    db_path,
    backups_root,
    *,
    retention: int = 20,
    expected_fingerprint=None,
    open_db,
    invalidate_cache=None,
    backup_files=(),
    backup_observer=None,
    rotation: BackupRotation | None = None,
    link_write=None,
    app_db_path=None,
    backup_reason: str = "rekordbox_mutation",
):
    """Unit-of-work for one master.db mutation. The order is load-bearing:

    (a) assert Rekordbox closed and, when ``expected_fingerprint`` is given,
        that the database still matches the dry-run snapshot - both BEFORE
        any backup;
    (b) timestamped backup, including any
        explicitly supplied Rekordbox support files;
    (c) ``handle = open_db(db_path)``;
    (d) yield the handle to the mutation body;
    (e) install the optional link journal hook, commit, then invalidate the cache;
    (f) apply retention only after successful completion;
    on exception BEFORE the commit: rollback and re-raise; after a durable
    commit nothing is ever rolled back; finally: close (a close failure
    never masks the primary error nor a successful commit).

    ``open_db`` is injected (production passes the pyrekordbox opener) so
    the unit-of-work stays testable and remains the ONE mutation path.
    """
    db_path = Path(db_path)
    _assert_mutation_ready(db_path)
    if (
        expected_fingerprint is not None
        and fingerprint(db_path) != expected_fingerprint
    ):
        raise StaleSnapshotError(
            f"{db_path} changed since the dry-run snapshot; nothing was "
            "written and no backup was created. Run a fresh dry-run and retry."
        )
    # Accepted residual window: a non-Rekordbox external writer (e.g. a cloud
    # sync client resolving a conflict) can land between this check and
    # open_db. The check's placement (at entry, before backup/open) is what
    # SPEC-UNIFIED 5.11 and POC 09 specify; re-checking after open risks
    # spurious aborts from SQLite's own wal recovery at open. The backup
    # taken below still covers whatever state gets mutated.
    backup_path = create_backup(
        db_path,
        backups_root,
        retention=retention,
        extra_files=backup_files or (),
        app_db_path=app_db_path,
        reason=backup_reason,
        defer_rotation=True,
    )
    if backup_observer is not None:
        backup_observer(backup_path)
    handle = open_db(db_path)
    committed = False
    failing = False
    try:
        yield handle
        if link_write is not None:
            link_write.observe(handle, db_path)
        _assert_mutation_ready(db_path)  # opened since: said as such, nothing is written
        handle.commit()
        committed = True
        if link_write is not None and not link_write.observed:
            raise RuntimeError("Collection commit did not report its link evidence")
        # After a durable commit there is nothing to roll back: an exception
        # from here on (invalidate_cache, a late KeyboardInterrupt) must
        # propagate WITHOUT taking the rollback path — the caller must never
        # be told "rolled back" when the commit stuck.
        if invalidate_cache is not None:
            invalidate_cache()
    except BaseException:
        failing = True
        if not committed:
            try:
                handle.rollback()
            except Exception:
                # Secondary failure (e.g. dead connection) while the original
                # error is propagating. Preserve the initial failure.
                log.warning("Rollback failed before commit", exc_info=True)
        raise
    finally:
        try:
            handle.close()
        except Exception:
            if failing or committed:
                # Never let a close failure mask the real error, or make a
                # durable commit look like a failed mutation.
                log.warning("Database close failed. Skipping backup rotation.", exc_info=True)
                backup_path = None
            else:
                raise

    if backup_path and retention > 0:
        cleanup = rotation or BackupRotation()
        cleanup.schedule(backups_root, retention, backup_path)
        if rotation is None:
            cleanup.finish()
