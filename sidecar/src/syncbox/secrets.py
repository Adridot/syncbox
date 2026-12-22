"""Secrets at rest - unsigned-build path (SPEC-UNIFIED 6.7, POC #1 deferred).

Spotify OAuth tokens and the optional Deezer credential are stored here. They
are never written in cleartext to the settings DB or exports (3.6).

The sqlcipher3 store is keyed by a per-install random 0600 file in the app
data directory. Unsigned PyInstaller binaries have unstable code identities,
so Keychain migration remains deferred until a stable Developer ID exists.
The key never leaves the machine; this protects data at rest, not against a
local attacker using the same account.
"""

import os
import stat
import threading
from pathlib import Path

import sqlcipher3


class SecretsStore:
    def __init__(self, data_dir):
        data_dir = Path(data_dir)
        data_dir.mkdir(parents=True, exist_ok=True)
        self._key_path = data_dir / "secrets.key"
        self._db_path = data_dir / "secrets.db"
        self._conn = None
        self._lock = threading.Lock()

    def _key(self) -> str:
        try:
            fd = os.open(
                self._key_path,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0),
                0o600,
            )
        except FileExistsError:
            pass
        else:
            with os.fdopen(fd, "w") as handle:
                handle.write(os.urandom(32).hex())
                handle.flush()
                os.fsync(handle.fileno())

        try:
            fd = os.open(
                self._key_path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
            )
        except OSError as exc:
            raise ValueError("secrets.key must be a regular owner-only file") from exc
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise ValueError("secrets.key must be a regular owner-only file")
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "r") as handle:
                fd = -1
                key = handle.read().strip()
        finally:
            if fd >= 0:
                os.close(fd)

        try:
            raw = bytes.fromhex(key)
        except ValueError as exc:
            raise ValueError("secrets.key is not a valid 32-byte key") from exc
        if len(raw) != 32:
            raise ValueError("secrets.key is not a valid 32-byte key")
        return raw.hex()

    def _connect(self):
        if self._conn is None:
            # HTTP handlers and metadata workers share this connection.
            # Store operations own their lock, independently of api.Deps.lock.
            conn = sqlcipher3.connect(str(self._db_path), check_same_thread=False)
            # Raw-key form: PRAGMA key = "x'<64 hex>'" (no KDF passphrase).
            conn.execute(f"PRAGMA key = \"x'{self._key()}'\"")
            conn.execute(
                "CREATE TABLE IF NOT EXISTS secret (name TEXT PRIMARY KEY, value TEXT NOT NULL)"
            )
            conn.commit()
            self._conn = conn
        return self._conn

    def get(self, name: str) -> str | None:
        with self._lock:
            row = self._connect().execute(
                "SELECT value FROM secret WHERE name = ?", (name,)
            ).fetchone()
            return row[0] if row else None

    def set(self, name: str, value: str) -> None:
        self.set_many({name: value})

    def set_many(self, values: dict[str, str]) -> None:
        """Publish related values in one transaction, including token rotation."""
        with self._lock, self._connect() as conn:
            conn.executemany(
                "INSERT INTO secret (name, value) VALUES (?, ?) "
                "ON CONFLICT(name) DO UPDATE SET value = excluded.value",
                values.items(),
            )

    def delete(self, name: str) -> None:
        self.delete_many([name])

    def delete_many(self, names: list[str]) -> None:
        with self._lock, self._connect() as conn:
            conn.executemany("DELETE FROM secret WHERE name = ?", ((name,) for name in names))

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                self._conn.close()
                self._conn = None
