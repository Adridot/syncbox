"""Timestamped Rekordbox database/support-file backups and safe restore
(SPEC-01 1.3, SPEC-UNIFIED 3.1/5.1).

A backup precedes every mutation. Restore validates the backup name
against path traversal, requires Rekordbox closed, and snapshots the
current database first so the restore is itself reversible.
"""

import errno
import fcntl
import hashlib
import json
import logging
import os
import re
import shutil
import sqlite3
import tempfile
from datetime import datetime
from importlib import import_module
from pathlib import Path

from syncbox.safety.paths import is_macos_litter

_PRE_RECOVERY = "pre_recovery"
_PREFIX = "rekordbox-db-"
_NAME = re.compile(r"^rekordbox-db-(\d{8}-\d{6})(?:-(\d+))?$")
_EXTRA_DIR = "extra"
_SYNCBOX_DIR = "syncbox"
_MANIFEST = "manifest.json"
_PENDING_EVENT_DELETE = ".pending-event-delete"
_RESTORE_JOURNAL = "restore-journal.json"
# Keep the 0.10.0 tiers. Only periods with a backup count toward each limit.
_TIER_LIMITS = (("hour", 48), ("day", 30), ("week", 12), ("month", 12))

log = logging.getLogger(__name__)


def _timestamp() -> str:
    return datetime.now().strftime("%Y%m%d-%H%M%S")


def _sidecars(db_path: Path) -> tuple[Path, Path]:
    return (
        db_path.with_name(db_path.name + "-wal"),
        db_path.with_name(db_path.name + "-shm"),
    )


def _assert_mutation_ready(db_path: Path) -> None:
    # process_guard ships as its own safety module; resolving it at call time
    # keeps import order across safety modules flat and gives tests a seam
    # (sys.modules) to substitute the guard.
    import_module("syncbox.safety.process_guard").assert_mutation_ready(db_path)


def _extra_sources(db_path: Path, extra_files) -> list[tuple[Path, Path]]:
    """Validate extra Rekordbox files and map them below the backup root."""
    root = db_path.parent.resolve(strict=True)
    mapped = []
    for value in dict.fromkeys(Path(path) for path in extra_files):
        if value.is_symlink() or not value.is_file():
            raise FileNotFoundError(f"backup extra file is missing or unsafe: {value}")
        source = value.resolve(strict=True)
        try:
            relative = source.relative_to(root)
        except ValueError as exc:
            raise ValueError(
                f"backup extra file must live below the Rekordbox database directory: {value}"
            ) from exc
        if source == db_path.resolve(strict=True) or source in {
            path.resolve(strict=True) for path in _sidecars(db_path) if path.is_file()
        }:
            continue
        mapped.append((source, relative))
    return mapped


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _snapshot_sqlite(source: Path, destination: Path) -> None:
    source_connection = sqlite3.connect(
        f"{source.resolve().as_uri()}?mode=ro", uri=True
    )
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination_connection = sqlite3.connect(destination)
    try:
        source_connection.backup(destination_connection)
        result = destination_connection.execute("PRAGMA integrity_check").fetchone()[0]
        if result != "ok":
            raise ValueError(f"Syncbox snapshot failed integrity_check: {result}")
    finally:
        destination_connection.close()
        source_connection.close()


def _write_manifest(staging: Path, *, reason: str) -> None:
    files = sorted(
        path
        for path in staging.rglob("*")
        if path.is_file() and path.name != _MANIFEST and not is_macos_litter(path)
    )
    payload = {
        "schema": 1,
        "created_at": datetime.now().astimezone().isoformat(),
        "reason": reason,
        "files": {
            str(path.relative_to(staging)): {
                "size": path.stat().st_size,
                "sha256": _sha256(path),
            }
            for path in files
        },
    }
    (staging / _MANIFEST).write_text(
        json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )


def _validate_manifest(backup_dir: Path, *, verify_hashes: bool = True) -> dict:
    """ValueError: these files are not the ones of the backup. An OSError says
    nothing of them: the disk did not answer. No message holds a full path."""
    manifest_path = backup_dir / _MANIFEST
    if not manifest_path.is_file() or manifest_path.is_symlink():
        raise ValueError(f"backup manifest is missing or unsafe: {backup_dir.name}")
    try:
        payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    except ValueError as exc:  # not JSON, or not even text
        raise ValueError(f"backup manifest is invalid: {backup_dir.name}") from exc
    if (
        not isinstance(payload, dict)
        or payload.get("schema") != 1
        or not isinstance(payload.get("files"), dict)
        or not payload["files"]
    ):
        raise ValueError(f"backup manifest is unsupported: {backup_dir.name}")
    # The manifest must describe the EXACT file set. A file present on disk
    # but absent from the manifest would otherwise ride along unverified —
    # restore scans directories, so an undeclared extra/master.db would
    # overwrite the live database after the verified restore. What macOS leaves
    # when the folder is opened is no such file: a restore never copies it.
    actual = {
        str(path.relative_to(backup_dir))
        for path in backup_dir.rglob("*")
        if path.is_file()
        and path != manifest_path
        and path != backup_dir / _PENDING_EVENT_DELETE
        and not is_macos_litter(path)
    }
    undeclared = sorted(actual - set(payload["files"]))
    if undeclared:
        raise ValueError(
            "backup contains files missing from its manifest: "
            + ", ".join(undeclared)
        )
    for relative, expected in payload["files"].items():
        if is_macos_litter(relative):
            continue  # an earlier version could list one
        if (
            not isinstance(expected, dict)
            or not isinstance(expected.get("sha256"), str)
            or not re.fullmatch(r"[a-f0-9]{64}", expected["sha256"])
        ):
            raise ValueError(f"backup manifest entry is invalid: {relative}")
        raw_path = backup_dir / relative
        if raw_path.is_symlink():
            raise ValueError(f"backup manifest file is unsafe: {relative}")
        path = raw_path.resolve(strict=False)
        try:
            path.relative_to(backup_dir.resolve(strict=True))
        except ValueError as exc:
            raise ValueError(
                f"backup manifest path escapes its root: {relative}"
            ) from exc
        if not path.is_file():
            raise ValueError(f"backup manifest file is missing or unsafe: {relative}")
        if path.stat().st_size != expected.get("size") or (
            verify_hashes and _sha256(path) != expected["sha256"]
        ):
            raise ValueError(f"backup file failed verification: {relative}")
    return payload


def _discard_leftovers(backups_root: Path, *targets) -> None:
    """What a cut left half copied: a whole database, that nothing finishes. One
    engine runs at a time, and it settles its journal before anything else."""
    for one in backups_root.glob(".incoming-*"):
        shutil.rmtree(one, ignore_errors=True)
    for target in targets:
        for one in target.parent.glob(f"{target.name}*.restore-tmp"):
            one.unlink(missing_ok=True)


def create_backup(
    db_path,
    backups_root,
    retention: int = 20,
    *,
    extra_files=(),
    app_db_path=None,
    reason: str = "rekordbox_mutation",
    defer_rotation: bool = False,
) -> Path:
    """Copy master.db, SQLite sidecars, and selected Rekordbox support files.

    Same-second collisions get a ``-<n>`` suffix starting at 2 (POC 09
    measured that this really happens). Keeps the ``retention`` most
    recent backups (0 = unlimited); the backup just created is never
    rotated away. Mutations defer rotation until the operation succeeds.
    """
    db_path = Path(db_path)
    backups_root = Path(backups_root)
    if not db_path.is_file():
        raise FileNotFoundError(f"database not found: {db_path}")
    extras = _extra_sources(db_path, extra_files)
    backups_root.mkdir(parents=True, exist_ok=True)
    if reason != _PRE_RECOVERY:  # there, they are what the recovery publishes
        _discard_leftovers(backups_root, *(Path(p) for p in (db_path, app_db_path) if p))

    # Copy into a dot-prefixed staging dir first, then rename into the final
    # timestamped name. A copy that dies half-way (disk full, interrupt, crash)
    # must never leave a truncated dir that looks like a valid backup: the
    # staging name never matches _NAME, so rotation and restore cannot see it.
    staging = Path(tempfile.mkdtemp(prefix=".incoming-", dir=backups_root))
    try:
        shutil.copy2(db_path, staging / db_path.name)
        for sidecar in _sidecars(db_path):
            if sidecar.is_file():
                shutil.copy2(sidecar, staging / sidecar.name)
        for source, relative in extras:
            destination = staging / _EXTRA_DIR / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, destination)
        if app_db_path is not None:
            app_db_path = Path(app_db_path)
            if not app_db_path.is_file():
                raise FileNotFoundError(f"Syncbox database not found: {app_db_path}")
            _snapshot_sqlite(app_db_path, staging / _SYNCBOX_DIR / app_db_path.name)
        copied_pairs = [(db_path, staging / db_path.name)]
        copied_pairs.extend(
            (sidecar, staging / sidecar.name)
            for sidecar in _sidecars(db_path)
            if sidecar.is_file()
        )
        copied_pairs.extend(
            (source, staging / _EXTRA_DIR / relative) for source, relative in extras
        )
        for source, copied in copied_pairs:
            if _sha256(source) != _sha256(copied):
                raise ValueError(f"backup copy verification failed: {source}")
        _write_manifest(staging, reason=reason)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise

    stamp = _timestamp()
    dest = backups_root / f"{_PREFIX}{stamp}"
    suffix = 1
    while True:
        try:
            staging.rename(dest)
            break
        except OSError as exc:
            # Same-second collision: the final name already exists (EEXIST, or
            # ENOTEMPTY when renaming onto a non-empty dir on POSIX).
            if exc.errno not in (errno.EEXIST, errno.ENOTEMPTY):
                shutil.rmtree(staging, ignore_errors=True)
                raise
            suffix += 1
            dest = backups_root / f"{_PREFIX}{stamp}-{suffix}"

    if not defer_rotation:
        rotate_backups(backups_root, retention, just_created=dest)
    return dest


def _backup_dirs_oldest_first(backups_root: Path) -> list[Path]:
    # Sort on (timestamp, numeric collision suffix), not the raw name:
    # lexicographically "-10" would sort before "-2". Entries that do not
    # match the backup naming scheme are never rotation candidates.
    keyed = []
    for child in backups_root.iterdir():
        match = _NAME.match(child.name)
        if match and not child.is_symlink() and child.is_dir():
            keyed.append((match.group(1), int(match.group(2) or 1), child))
    keyed.sort(key=lambda item: item[:2])
    return [child for _, _, child in keyed]


def list_backups(backups_root, *, verify_hashes: bool = True) -> list[dict]:
    """List backup folders, optionally limiting validation to metadata.

    The HTTP inventory must not read gigabytes of audio analysis and database
    files under the application lock. Restoration always verifies every hash.
    """
    root = Path(backups_root)
    if not root.is_dir():
        return []
    out = []
    for child in reversed(_backup_dirs_oldest_first(root)):
        try:
            manifest = _validate_manifest(child, verify_hashes=verify_hashes)
            verification = "verified" if verify_hashes else "unchecked"
        except (OSError, ValueError):
            manifest = {}
            verification = "invalid" if (child / _MANIFEST).exists() else "unavailable"
        files = sorted(
            f
            for f in child.rglob("*")
            if f.is_file() and f.name != _PENDING_EVENT_DELETE and not is_macos_litter(f)
        )
        out.append(
            {
                "name": child.name,
                "files": [str(f.relative_to(child)) for f in files],
                "size_bytes": sum(f.stat().st_size for f in files),
                "reason": manifest.get("reason"),
                "verification": verification,
                "verified": verification == "verified",
                "coherent": any(
                    str(relative).startswith(f"{_SYNCBOX_DIR}/")
                    for relative in manifest.get("files", {})
                ),
                "pinned": (child / _PENDING_EVENT_DELETE).is_file(),
            }
        )
    return out


def verify_backup(
    name, backups_root, db_path, *, app_db_path=None, validate_app=None
) -> tuple[Path, dict]:
    """Every check a restore makes on a backup, without restoring it.

    A ValueError means this copy cannot be trusted. A drive that left in the
    meantime is a FileNotFoundError, as for a name that is gone, and a disk that
    does not answer an OSError: neither says anything of the copy.
    """
    source = _resolve_backup_dir(name, Path(backups_root))
    db_name = Path(db_path).name
    try:
        # Legacy Rekordbox-only snapshots can lack a manifest. Restoring both
        # databases requires a verified pair.
        if app_db_path is None and not (source / _MANIFEST).exists():
            manifest = {"files": {}}
            if not (source / db_name).is_file():
                raise FileNotFoundError(f"backup {name!r} does not contain {db_name}")
        else:
            manifest = _validate_manifest(source)
            if db_name not in manifest["files"]:
                raise ValueError(f"backup {name!r} does not contain {db_name}")
        if app_db_path is not None:
            relative = f"{_SYNCBOX_DIR}/{Path(app_db_path).name}"
            if relative not in manifest["files"]:
                raise ValueError(
                    f"backup {name!r} does not contain a coherent Syncbox database"
                )
            if validate_app is not None:
                validate_app(source / relative)
    except (OSError, ValueError):
        if not source.is_dir():
            raise FileNotFoundError(f"no such backup: {name!r}") from None
        raise
    return source, manifest


def live_digests(db_path) -> dict[str, str]:
    """What tells one state of the Rekordbox database from another: its digest,
    and the one of what waits beside it."""
    db_path = Path(db_path)
    return {
        path.name: _sha256(path)
        for path in (db_path, _sidecars(db_path)[0])
        if path.is_file() and path.stat().st_size
    }


def is_live(manifest: dict, db_path, digests: dict[str, str]) -> bool:
    """True when the Rekordbox database is, byte for byte, the one of the backup."""
    db_path = Path(db_path)
    return digests == {
        path.name: manifest["files"][path.name]["sha256"]
        for path in (db_path, _sidecars(db_path)[0])
        if manifest["files"].get(path.name, {}).get("size")
    }


def _bucket_key(path: Path, tier: str):
    match = _NAME.match(path.name)
    stamp = datetime.strptime(match.group(1), "%Y%m%d-%H%M%S")
    if tier == "hour":
        return stamp.strftime("%Y%m%d-%H")
    if tier == "day":
        return stamp.date().isoformat()
    if tier == "week":
        year, week, _ = stamp.isocalendar()
        return year, week
    return stamp.strftime("%Y-%m")


def rotate_backups(backups_root: Path, retention: int, just_created: Path) -> None:
    # Event deletion still needs to finish its file work after the DB commit.
    # Defer cleanup to a subsequent successful write while recovery is pending.
    if retention <= 0 or (just_created / _PENDING_EVENT_DELETE).is_file():
        return
    candidates = _backup_dirs_oldest_first(backups_root)
    keep = set(candidates[-retention:])
    keep.add(just_created)
    for tier, limit in _TIER_LIMITS:
        seen = set()
        for candidate in reversed(candidates):
            key = _bucket_key(candidate, tier)
            if key in seen:
                continue
            seen.add(key)
            keep.add(candidate)
            if len(seen) >= limit:
                break
    gone = 0
    for stale in candidates:
        if stale in keep:
            continue
        if (stale / _PENDING_EVENT_DELETE).is_file():
            continue
        shutil.rmtree(stale)
        gone += 1
    if gone:
        log.info("%d old backups removed, %d kept", gone, len(candidates) - gone)


def pin_backup(backup_dir) -> Path:
    """Exclude an event-deletion recovery backup from retention rotation."""
    backup_dir = Path(backup_dir)
    if backup_dir.is_symlink() or not backup_dir.is_dir():
        raise FileNotFoundError(f"backup directory is missing or unsafe: {backup_dir}")
    marker = backup_dir / _PENDING_EVENT_DELETE
    if marker.is_symlink() or (marker.exists() and not marker.is_file()):
        raise ValueError(f"pending backup marker is unsafe: {marker}")
    flags = os.O_WRONLY | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(marker, flags, 0o600)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)
    directory_fd = os.open(backup_dir, os.O_RDONLY)
    try:
        os.fsync(directory_fd)
    finally:
        os.close(directory_fd)
    return marker


def unpin_backup(backup_dir) -> None:
    """Return a completed or rolled-back event backup to normal rotation."""
    backup_dir = Path(backup_dir)
    marker = backup_dir / _PENDING_EVENT_DELETE
    try:
        marker.unlink()
    except FileNotFoundError:
        return
    directory_fd = os.open(backup_dir, os.O_RDONLY)
    try:
        os.fsync(directory_fd)
    finally:
        os.close(directory_fd)


def _resolve_backup_dir(name, backups_root: Path) -> Path:
    """Validate ``name`` and return the backup directory it designates.

    Path traversal is the attack here: the name must be a plain directory
    name resolving to a direct child of the backups root, nothing else.
    """
    if (
        not isinstance(name, str)
        or not name
        or name in (".", "..")
        or "/" in name
        or chr(92) in name  # backslash: Windows separator, rejected everywhere
    ):
        raise ValueError(f"invalid backup name: {name!r}")
    root = backups_root.resolve(strict=True)
    target = (root / name).resolve()
    # Strictly a direct child of the backups root; also rejects symlinks
    # inside the root that point anywhere else.
    if target.parent != root or target.name != name:
        raise ValueError(f"backup name escapes the backups root: {name!r}")
    if not target.is_dir():
        raise FileNotFoundError(f"no such backup: {name!r}")
    return target


def _backed_extra_targets(
    backup_dir: Path, db_path: Path, *, app_db_path=None
) -> list[tuple[Path, Path]]:
    root = backup_dir / _EXTRA_DIR
    if not root.exists():
        return []
    if root.is_symlink() or not root.is_dir():
        raise ValueError(f"invalid extra backup directory: {root}")
    live_root = db_path.parent.resolve(strict=False)
    # Support files may never masquerade as the databases themselves: those
    # are restored through their own verified, staged paths only.
    forbidden = {db_path.resolve(strict=False)}
    forbidden.update(path.resolve(strict=False) for path in _sidecars(db_path))
    if app_db_path is not None:
        app_db_path = Path(app_db_path)
        forbidden.add(app_db_path.resolve(strict=False))
        forbidden.update(path.resolve(strict=False) for path in _sidecars(app_db_path))
    targets = []
    for source in sorted(root.rglob("*")):
        if source.is_symlink():
            raise ValueError(f"backup contains an unsafe symlink: {source.name}")
        if not source.is_file() or is_macos_litter(source):
            continue
        relative = source.relative_to(root)
        if relative.is_absolute() or ".." in relative.parts:
            raise ValueError(
                f"backup extra path escapes the database directory: {relative}"
            )
        target = (live_root / relative).resolve(strict=False)
        try:
            target.relative_to(live_root)
        except ValueError as exc:
            raise ValueError(
                f"backup extra path escapes the database directory: {relative}"
            ) from exc
        if target in forbidden:
            raise ValueError(
                f"backup extra path targets a protected database file: {relative}"
            )
        targets.append((source, target))
    return targets


def restore_extra_files(
    backup_dir, db_path, *, required_files=(), app_db_path=None
) -> list[Path]:
    """Atomically restore support files, validating required paths first."""
    db_path = Path(db_path)
    targets = _backed_extra_targets(
        Path(backup_dir), db_path, app_db_path=app_db_path
    )
    available = {target.resolve(strict=False) for _, target in targets}
    required = {Path(path).resolve(strict=False) for path in required_files}
    missing = sorted(str(path) for path in required - available)
    if missing:
        raise FileNotFoundError(
            "backup is missing required support files: " + ", ".join(missing)
        )
    restored = []
    for source, target in targets:
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, temp_name = tempfile.mkstemp(prefix=".syncbox-restore-", dir=target.parent)
        os.close(fd)
        temp = Path(temp_name)
        try:
            shutil.copy2(source, temp)
            with temp.open("rb") as stream:
                os.fsync(stream.fileno())
            os.replace(temp, target)
            directory_fd = os.open(target.parent, os.O_RDONLY)
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
        except BaseException:
            temp.unlink(missing_ok=True)
            raise
        restored.append(target)
    return restored


def _fullsync_file(path: Path) -> None:
    """Flush file bytes to durable storage. On macOS fsync alone only
    reaches the drive cache; F_FULLFSYNC asks for real persistence
    (Apple fsync(2))."""
    fd = os.open(path, os.O_RDONLY)
    try:
        if hasattr(fcntl, "F_FULLFSYNC"):
            try:
                fcntl.fcntl(fd, fcntl.F_FULLFSYNC)
                return
            except OSError:
                pass
        os.fsync(fd)
    finally:
        os.close(fd)


def _fsync_dir(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _stage_copy(source: Path, target: Path) -> dict:
    """Copy ``source`` next to ``target`` and fsync it, ready for os.replace."""
    staged = target.with_name(target.name + ".restore-tmp")
    try:
        shutil.copy2(source, staged)
        _fullsync_file(staged)
    except BaseException:
        staged.unlink(missing_ok=True)
        raise
    return {"staged": str(staged), "target": str(target), "sha256": _sha256(staged)}


def _stage_restore(
    source: Path, db_path: Path, app_db_path, prepare_app=None
) -> tuple[list[dict], list[str]]:
    """Stage EVERY file of the restore set before anything is published.

    Returns (replacements, removals): each replacement is a fsynced staged
    sibling of its target plus the expected hash; removals are live sidecar
    files the restored databases must not be paired with. Nothing visible
    is modified here; a failure unstages everything. ``prepare_app`` edits the
    staged Syncbox database, so that what it changes is published with it.
    """
    replacements: list[dict] = []
    removals: list[str] = []
    try:
        backed_up_db = source / db_path.name
        replacements.append(_stage_copy(backed_up_db, db_path))
        for live_sidecar, backed_sidecar in zip(
            _sidecars(db_path), _sidecars(backed_up_db)
        ):
            if backed_sidecar.is_file():
                replacements.append(_stage_copy(backed_sidecar, live_sidecar))
            else:
                removals.append(str(live_sidecar))
        for extra_source, target in _backed_extra_targets(
            source, db_path, app_db_path=app_db_path
        ):
            target.parent.mkdir(parents=True, exist_ok=True)
            replacements.append(_stage_copy(extra_source, target))
        if app_db_path is not None:
            backed_up_app = source / _SYNCBOX_DIR / app_db_path.name
            staged = app_db_path.with_name(app_db_path.name + ".restore-tmp")
            staged.unlink(missing_ok=True)
            try:
                # A fresh SQLite snapshot of the backed-up app DB: compact,
                # integrity-checked, and independent of any wal the backup
                # may carry.
                _snapshot_sqlite(backed_up_app, staged)
                if prepare_app is not None:
                    prepare_app(staged)
                _fullsync_file(staged)
            except BaseException:
                staged.unlink(missing_ok=True)
                raise
            removals.extend(str(path) for path in _sidecars(app_db_path))
            replacements.append(
                {
                    "staged": str(staged),
                    "target": str(app_db_path),
                    "sha256": _sha256(staged),
                }
            )
    except BaseException:
        for entry in replacements:
            Path(entry["staged"]).unlink(missing_ok=True)
        raise
    return replacements, removals


def _publish_restore(replacements: list[dict], removals: list[str]) -> None:
    """Apply a journaled restore plan. Idempotent: crash recovery re-runs it,
    accepting targets that already carry the journaled bytes."""
    directories = set()
    for target in removals:
        target = Path(target)
        target.unlink(missing_ok=True)
        directories.add(target.parent)
    for entry in replacements:
        staged = Path(entry["staged"])
        target = Path(entry["target"])
        if staged.exists():
            os.replace(staged, target)
        elif not (target.is_file() and _sha256(target) == entry["sha256"]):
            raise ValueError(f"restore publication lost its staged file: {target}")
        directories.add(target.parent)
    for directory in directories:
        _fsync_dir(directory)


def _can_complete(replacements: list[dict]) -> bool:
    for entry in replacements:
        staged = Path(entry["staged"])
        # Publication always prefers a staged file. Never approve a corrupt
        # one just because the current target happens to match.
        if staged.exists():
            if not staged.is_file() or _sha256(staged) != entry["sha256"]:
                return False
            continue
        target = Path(entry["target"])
        if target.is_file() and _sha256(target) == entry["sha256"]:
            continue
        return False
    return True


def _write_restore_journal(journal_dir: Path, payload: dict) -> None:
    journal_dir.mkdir(parents=True, exist_ok=True)
    journal = journal_dir / _RESTORE_JOURNAL
    tmp = journal.with_name(journal.name + ".tmp")
    tmp.write_text(
        json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    _fullsync_file(tmp)
    os.replace(tmp, journal)
    _fsync_dir(journal_dir)


def _clear_restore_journal(journal_dir: Path) -> None:
    (Path(journal_dir) / _RESTORE_JOURNAL).unlink(missing_ok=True)
    _fsync_dir(Path(journal_dir))


def _check_restore_target(db_path: Path) -> bool:
    """Require Rekordbox closed and report whether there is a DB to save."""
    try:
        _assert_mutation_ready(db_path)
    except FileNotFoundError:
        # The guard checks both processes before the file. A missing live
        # database is a supported recovery case.
        return False
    return True


def _execute_journaled_restore(
    source: Path, db_path: Path, app_db_path, journal_dir: Path, *, snapshot, prepare_app=None
) -> None:
    """Stage, journal, then publish one restore as a single recoverable unit.

    The journal is durable BEFORE the first live file is replaced, so a
    crash at any point leaves either a completable staged set (rolled
    forward on recovery) or a pre-restore snapshot to roll back to. A
    synchronous publication error rolls back to the snapshot immediately
    by restoring it through this same journaled path.
    """
    replacements, removals = _stage_restore(source, db_path, app_db_path, prepare_app)
    try:
        # A long copy can outlive the original process check. Abort before
        # writing a journal that would automatically replay this operation.
        _check_restore_target(db_path)
    except BaseException:
        for entry in replacements:
            Path(entry["staged"]).unlink(missing_ok=True)
        raise
    _write_restore_journal(
        Path(journal_dir),
        {
            "schema": 1,
            "created_at": datetime.now().astimezone().isoformat(),
            "source": str(source),
            "snapshot": str(snapshot) if snapshot is not None else None,
            "db_path": str(db_path),
            "app_db_path": str(app_db_path) if app_db_path is not None else None,
            "replacements": replacements,
            "removals": removals,
        },
    )
    try:
        _publish_restore(replacements, removals)
    except BaseException:
        for entry in replacements:
            Path(entry["staged"]).unlink(missing_ok=True)
        if snapshot is not None:
            _execute_journaled_restore(
                Path(snapshot), db_path, app_db_path, journal_dir, snapshot=None
            )
        raise
    _clear_restore_journal(journal_dir)


def _save_what_came_after(payload: dict, db_path: Path, journal_dir: Path) -> None:
    """Days can pass between the cut and this start, with Rekordbox used in the
    meantime: a state that is neither side of the restore is work of the user.
    Finishing would erase it, so it gets a backup of its own first."""
    snapshot = payload.get("snapshot")
    known = {entry["sha256"] for entry in payload.get("replacements") or []}
    if snapshot:
        try:
            files = _validate_manifest(Path(snapshot), verify_hashes=False)["files"]
            known.update(entry["sha256"] for entry in files.values())
        except (OSError, ValueError):
            pass  # unknown: one backup too many is the safe side
    if set(live_digests(db_path).values()) <= known:
        return
    app_db_path = payload.get("app_db_path")
    root = Path(payload["source"]).parent
    saved = create_backup(
        db_path,
        root if root.is_dir() else journal_dir / "backups",  # its drive is away
        retention=0,
        app_db_path=app_db_path if app_db_path and Path(app_db_path).is_file() else None,
        reason=_PRE_RECOVERY,
    )
    log.warning("Rekordbox changed after the interrupted restore: saved as %s", saved.name)


def recover_restore(journal_dir) -> str | None:
    """Resolve an interrupted restore recorded in ``journal_dir``.

    Runs at composition-root startup (before the app DB is opened) and
    before any new restore. What Rekordbox wrote since the cut is saved first.
    Rolls the interrupted restore forward when the
    journaled staged/target set is intact, otherwise rolls the whole
    Rekordbox + Syncbox pair back to the pre-restore snapshot. Returns
    'completed', 'rolled_back', or None when there is nothing to recover.
    """
    journal_dir = Path(journal_dir)
    journal = journal_dir / _RESTORE_JOURNAL
    if not journal.is_file():
        return None
    payload = json.loads(journal.read_text(encoding="utf-8"))
    # A crash can span a reboot. The process check made by the original
    # restore is no longer valid for either replay or rollback.
    db_path = Path(payload["db_path"])
    if _check_restore_target(db_path):
        _save_what_came_after(payload, db_path, Path(journal_dir))
    replacements = payload.get("replacements") or []
    removals = payload.get("removals") or []
    if _can_complete(replacements):
        _check_restore_target(db_path)
        _publish_restore(replacements, removals)
        _clear_restore_journal(journal_dir)
        log.warning("completed an interrupted backup restore at recovery")
        return "completed"
    snapshot = payload.get("snapshot")
    if snapshot and Path(snapshot).is_dir():
        _validate_manifest(Path(snapshot))
        for entry in replacements:
            Path(entry["staged"]).unlink(missing_ok=True)
        app_db_path = (
            Path(payload["app_db_path"]) if payload.get("app_db_path") else None
        )
        _execute_journaled_restore(
            Path(snapshot),
            db_path,
            app_db_path,
            journal_dir,
            snapshot=None,
        )
        log.warning("rolled back an interrupted backup restore at recovery")
        return "rolled_back"
    raise ValueError(
        "an interrupted restore can neither be completed nor rolled back; "
        f"keep {journal} and the backups directory for manual recovery"
    )


def restore_backup(
    name,
    backups_root,
    db_path,
    *,
    app_db_path=None,
    journal_dir=None,
    validate_app=None,
    prepare_app=None,
) -> Path | None:
    """Restore the named backup over the live database.

    Returns the path of the pre-restore snapshot taken from the current
    database, which makes the restore itself reversible (SPEC-01 1.3:
    a restore leaves two backups behind) — or None when no live database
    exists (the disaster case restore exists for: nothing to snapshot,
    Rekordbox-closed still enforced).

    The replacement itself is journaled: every component (master.db, its
    wal/shm, support extras, and the Syncbox DB) is staged and fsynced
    before the first live file changes, so the Rekordbox + Syncbox pair is
    recovered as one unit after a crash (see :func:`recover_restore`).
    """
    backups_root = Path(backups_root)
    db_path = Path(db_path)
    app_db_path = Path(app_db_path) if app_db_path is not None else None
    journal_dir = (
        Path(journal_dir)
        if journal_dir is not None
        else (app_db_path.parent if app_db_path is not None else backups_root)
    )
    # An earlier interrupted restore must be resolved before a new one may
    # touch the same files.
    recover_restore(journal_dir)

    source, _ = verify_backup(
        name, backups_root, db_path, app_db_path=app_db_path, validate_app=validate_app
    )
    snapshot = None
    if _check_restore_target(db_path):
        # retention=0 here: rotating during a restore could delete the very
        # backup being restored.
        current_extras = [
            target
            for _, target in _backed_extra_targets(
                source, db_path, app_db_path=app_db_path
            )
            if target.is_file() and not target.is_symlink()
        ]
        snapshot = create_backup(
            db_path,
            backups_root,
            retention=0,
            extra_files=current_extras,
            app_db_path=app_db_path,
            reason="pre_restore",
        )

    _execute_journaled_restore(
        source,
        db_path,
        app_db_path,
        journal_dir,
        snapshot=snapshot,
        prepare_app=prepare_app,
    )
    log.info(
        "restored backup %s, the previous state is in %s",
        source.name,
        snapshot.name if snapshot else "none",
    )
    return snapshot
