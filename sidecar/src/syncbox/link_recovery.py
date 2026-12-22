"""Publish Syncbox links once after a separately committed collection write.

The durable intent lives in the app DB. Recovery reads the collection through
an independent connection and never replays a Rekordbox operation.
"""

import hashlib
import json
import logging
import sqlite3
from collections import Counter
from contextlib import closing
from pathlib import Path

import sqlcipher3
from sqlalchemy import event

from syncbox import rb, rb_write, repos, source_identity
from syncbox.safety import process_guard
from syncbox.safety.mutate import fingerprint
from syncbox.safety.paths import resolve_stored_path
from syncbox.safety.statuses import RB_DATA_STATUS_SOFT_DELETED

log = logging.getLogger(__name__)


class LinkRecoveryRequired(RuntimeError):
    """The collection and application databases require reconciliation."""


def pending(conn):
    return conn.execute("SELECT 1 FROM pending_links LIMIT 1").fetchone() is not None


def _digest(value):
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(encoded.encode()).hexdigest()


def _targets(plan):
    if plan["kind"] == "duplicate":
        return [plan["keeper"], *plan["losers"]]
    return sorted({content for _, content in plan["links"]})


def _rows(execute, query, ids):
    """Stay within the SQLite variable limit on large playlists."""
    ordered = sorted(set(ids))
    result = []
    for offset in range(0, len(ordered), 400):
        args = tuple(ordered[offset : offset + 400])
        sql = query.format(ids=",".join("?" for _ in args))
        result.extend(list(row) for row in execute(sql, args))
    return result


# Named one by one: with "*", a column added by an update would change the
# digest of an operation interrupted before it, and block its recovery for good.
_TRACK = (
    "t.id, t.spotify_track_id, t.title, t.artist, t.duration_ms, t.isrc, t.status, "
    "t.content_id, t.confidence, t.staging_file_path, t.prior_status, t.updated_at, "
    "t.selected_local_path, t.selected_local_sha256"
)
_LIBRARY_TRACK = f"{_TRACK}, t.source_id, t.match_method, t.tags"
_EVENT_TRACK = (
    f"{_TRACK}, t.event_id, t.added_after_apply, t.origin, t.source_provider, "
    "t.source_item_id, t.source_url, t.source_import_id, t.source_position, "
    "t.chosen_content_id"
)
_EVENT = (
    "id, name, slug, default_tag, spotify_playlist_id, staging_dir, status, "
    "applied_at, created_at, delete_phase"
)


def _local_state(conn, plan):
    """Bind the plan to the original owners and row values, including choices."""
    library = (
        f"SELECT {_LIBRARY_TRACK}, s.spotify_playlist_id, s.created_at FROM library_tracks t "
        "JOIN sources s ON s.id=t.source_id "
    )
    events = (
        f"SELECT {_EVENT_TRACK}, e.slug, e.created_at FROM event_tracks t "
        "JOIN events e ON e.id=t.event_id "
    )
    if plan["kind"] == "duplicate":
        return [
            _rows(
                conn.execute,
                base + f"WHERE t.{column} IN ({{ids}}) ORDER BY t.id",
                plan["losers"],
            )
            for base, column in (
                (library, "content_id"),
                (events, "content_id"),
                (events, "chosen_content_id"),
            )
        ]
    ids = [row for row, _ in plan["links"]]
    if plan["kind"] == "library":
        return _rows(conn.execute, library + "WHERE t.id IN ({ids}) ORDER BY t.id", ids)
    if plan["kind"] != "event":
        raise ValueError("unknown link operation")
    return [
        _rows(
            conn.execute,
            f"SELECT {_EVENT} FROM events WHERE id IN ({{ids}})",
            [plan["event"]],
        ),
        _rows(
            conn.execute,
            f"SELECT {_EVENT_TRACK} FROM event_tracks t "
            "WHERE t.event_id IN ({ids}) ORDER BY t.id",
            [plan["event"]],
        ),
    ]


def _active(rows):
    return [row for row in rows if not int(row[2] or 0)]


def _collection(execute, plan):
    """Read the exact tracks, cues, tag links and ordered playlist occurrences."""
    ids = _targets(plan)
    state = {}
    for table, key, fields in (
        ("djmdContent", "ID", "FolderPath, ISRC, Length"),
        ("djmdSongMyTag", "ContentID", "ContentID, MyTagID"),
        ("djmdSongPlaylist", "ContentID", "ContentID, PlaylistID, TrackNo"),
        ("djmdCue", "ContentID", "ContentID"),
    ):
        state[table] = _rows(
            execute,
            f"SELECT ID, UUID, rb_local_deleted, rb_data_status, rb_local_usn, {fields} "
            f"FROM {table} WHERE {key} IN ({{ids}}) ORDER BY ID",
            ids,
        )
    tag_ids = [row[-1] for row in _active(state["djmdSongMyTag"])]
    playlist_ids = [row[-2] for row in _active(state["djmdSongPlaylist"])]
    if plan["kind"] == "event":
        tag_ids.append(plan["tag"])
        playlist_ids.append(plan["playlist"])
    state["tags"] = _rows(
        execute,
        "SELECT ID, UUID, rb_local_deleted, rb_local_usn, ParentID, Name "
        "FROM djmdMyTag WHERE ID IN ({ids}) ORDER BY ID",
        tag_ids,
    )
    state["playlist"] = _rows(
        execute,
        "SELECT ID, UUID, rb_local_deleted, rb_local_usn, ParentID, Name, Attribute, SmartList "
        "FROM djmdPlaylist WHERE ID IN ({ids}) ORDER BY ID",
        playlist_ids,
    )
    state["usn"] = [
        row[0]
        for row in execute(
            "SELECT int_1 FROM agentRegistry WHERE registry_id='localUpdateCount'"
        )
    ]
    return state


def _verify_effects(before, after, plan):
    """Reject an incomplete write before recording it as a valid outcome."""
    tags = {(row[-2], row[-1]) for row in _active(after["djmdSongMyTag"])}
    if plan["kind"] == "duplicate":
        keeper = plan["keeper"]
        if (
            len(before["usn"]) != 1
            or len(after["usn"]) != 1
            or after["usn"][0] <= before["usn"][0]
        ):
            raise ValueError("Missing collection update sequence")
        if any(
            not row[4] or not before["usn"][0] < row[4] <= after["usn"][0]
            for row in after["djmdContent"]
            if row[0] != keeper
        ):
            raise ValueError("Missing recording update sequence")
        tracks = _active(before["djmdContent"])
        old_tags = {(keeper, row[-1]) for row in _active(before["djmdSongMyTag"])}
        slots = Counter(
            (keeper, *row[-2:]) for row in _active(before["djmdSongPlaylist"])
        )
        actual = Counter(tuple(row[-3:]) for row in _active(after["djmdSongPlaylist"]))
        if (
            len(tracks) != len(_targets(plan))
            or tags != old_tags
            or slots != actual
            or before["djmdCue"] != after["djmdCue"]
            or any(row[-1] != keeper for row in _active(after["djmdCue"]))
        ):
            raise ValueError("Incomplete duplicate merge")
        return
    expected = plan.get("memberships", [])
    if plan["kind"] == "event":
        expected = [(content, plan["tag"]) for _, content in plan["links"]]
        smartlist = rb_write.smartlist_payload(plan["playlist"], plan["tag"])
        if not any(
            row[0] == plan["playlist"] and row[-2:] == [4, smartlist]
            for row in _active(after["playlist"])
        ):
            raise ValueError("Incomplete event playlist")
    active_tags = {row[0] for row in _active(after["tags"])}
    if any(
        (content, tag) not in tags or tag not in active_tags
        for content, tag in expected
    ):
        raise ValueError("Incomplete tag assignment")
    if plan["kind"] == "event" and plan["tag"] not in active_tags:
        raise ValueError("Missing event tag")


def _files(state, plan, storage_root):
    """Keep the original file identities so a replacement cannot validate a link."""
    removed = set(plan.get("losers", []))
    if len(state["djmdContent"]) != len(_targets(plan)):
        raise ValueError("missing recording")
    identities = []
    for row in state["djmdContent"]:
        content, uuid, deleted, status, _, raw = row[:6]
        if not uuid or bool(int(deleted)) != (content in removed):
            raise ValueError("unexpected recording identity")
        if content in removed:
            if int(status) != RB_DATA_STATUS_SOFT_DELETED:
                raise ValueError("unexpected deletion status")
            continue
        path = resolve_stored_path(raw, storage_root)
        identity = source_identity.file_identity(path)
        if not identity or (
            plan["kind"] == "duplicate" and identity != plan["keeper_identity"]
        ):
            raise ValueError("recording unavailable")
        identities.append([content, str(path), *identity])
    return identities


def _database(path):
    resolved = Path(path).resolve(strict=True)
    info = resolved.stat()
    return [str(resolved), info.st_dev, info.st_ino]


def _snapshot(path, plan):
    with closing(rb.open_readonly(path)) as db:
        db.execute("BEGIN")
        return _collection(db.execute, plan)


def _publish(conn, plan):
    """Apply typed assignments only. The journal never contains executable SQL."""
    if plan["kind"] == "duplicate":
        for table, column in (
            ("library_tracks", "content_id"),
            ("event_tracks", "content_id"),
            ("event_tracks", "chosen_content_id"),
        ):
            conn.executemany(
                f"UPDATE {table} SET {column} = ? WHERE {column} = ?",
                [(plan["keeper"], loser) for loser in plan["losers"]],
            )
        if any(_local_state(conn, plan)):
            raise sqlite3.IntegrityError("Some duplicate references were not moved")
    elif plan["kind"] == "library":
        updated = conn.executemany(
            "UPDATE library_tracks SET status='imported', content_id=?, updated_at=datetime('now') WHERE id=?",
            [(content, row) for row, content in plan["links"]],
        )
        if updated.rowcount != len(plan["links"]):
            raise sqlite3.IntegrityError("Incomplete library update")
    elif plan["kind"] == "event":
        updated = conn.executemany(
            "UPDATE event_tracks SET status='applied', content_id=?, added_after_apply=0, updated_at=? "
            "WHERE id=? AND event_id=?",
            [
                (content, plan["now"], row, plan["event"])
                for row, content in plan["links"]
            ],
        )
        if updated.rowcount != len(plan["links"]):
            raise sqlite3.IntegrityError("Incomplete event track update")
        event_row = conn.execute(
            "UPDATE events SET status=?, applied_at=? WHERE id=?",
            (plan["status"], plan["now"], plan["event"]),
        )
        if event_row.rowcount != 1:
            raise sqlite3.IntegrityError("Missing event")
    else:
        raise ValueError("unknown link operation")


class LinkWrite:
    """Commit local updates only after the nested mutation succeeds.

    The collection writer must stage them in its before_commit hook. A
    local-only context has no collection transaction to observe.
    """

    def __init__(self, conn, storage_root, **plan):
        self.conn = conn
        self.storage_root = storage_root
        self.plan = plan
        self.staged = False
        self.observed = False

    def __enter__(self):
        if pending(self.conn):
            raise LinkRecoveryRequired(
                "Verify the interrupted write before continuing."
            )
        return self

    def observe(self, handle, db_path):
        """Use the writer session after pyrekordbox assigns the final row USNs."""
        # These operations preserve the original playlist XML. pyrekordbox
        # otherwise rewrites it in place after the SQL transaction commits.
        if getattr(handle, "playlist_xml", None) is not None:
            handle.playlist_xml = None

        def capture(session):
            session.flush()
            execute = session.connection().exec_driver_sql
            after = _collection(execute, self.plan)
            before = _snapshot(db_path, self.plan)
            _verify_effects(before, after, self.plan)
            record = {
                "version": 1,
                "database": _database(db_path),
                "plan": self.plan,
                "local": _digest(_local_state(self.conn, self.plan)),
                "before": _digest(before),
                "after": _digest(after),
                "files": _files(after, self.plan, self.storage_root),
            }
            if self.conn.in_transaction:
                raise RuntimeError("link intent requires an independent commit")
            payload = json.dumps({"record": record, "checksum": _digest(record)})
            result = self.conn.execute(
                "INSERT INTO pending_links(id,payload) VALUES(1,?)", (payload,)
            )
            if result.rowcount != 1:
                raise RuntimeError("Could not save pending links")
            self.observed = True
            self.stage()

        event.listen(handle.session, "before_commit", capture, once=True)

    def stage(self):
        self.conn.execute("BEGIN")
        self.staged = True
        _publish(self.conn, self.plan)
        if self.observed:
            _clear(self.conn)

    def __exit__(self, exc_type, exc, tb):
        try:
            if exc_type is None:
                if not self.staged:
                    self.stage()
                self.conn.execute("COMMIT")
                self.staged = False
        finally:
            if self.staged and self.conn.in_transaction:
                self.conn.execute("ROLLBACK")


def _clear(conn):
    if conn.execute("DELETE FROM pending_links WHERE id=1").rowcount != 1:
        raise sqlite3.IntegrityError("Could not clear pending links")


def recover(conn, db_path, storage_root):
    """Return clean, repaired, uncommitted or blocked. Never write to the collection."""
    if not pending(conn):
        return "clean"
    if not db_path or not storage_root or conn.in_transaction:
        return "blocked"
    try:
        process_guard.assert_mutation_ready(db_path)
        with repos.transaction(conn):
            payload = json.loads(
                conn.execute("SELECT payload FROM pending_links WHERE id=1").fetchone()[
                    0
                ]
            )
            record = payload["record"]
            if (
                record["version"] != 1
                or _digest(record) != payload["checksum"]
                or record["database"] != _database(db_path)
            ):
                return "blocked"
            plan = record["plan"]
            if _digest(_local_state(conn, plan)) != record["local"]:
                return "blocked"
            start = fingerprint(db_path)
            state = _snapshot(db_path, plan)
            actual = _digest(state)
            if actual == record["after"]:
                if _files(state, plan, storage_root) != record["files"]:
                    return "blocked"
                outcome = "repaired"
            elif actual == record["before"]:
                outcome = "uncommitted"
            else:
                return "blocked"
            process_guard.assert_mutation_ready(db_path)
            if start != fingerprint(db_path) or record["database"] != _database(
                db_path
            ):
                return "blocked"
            if outcome == "repaired":
                _publish(conn, plan)
            _clear(conn)
    except (
        OSError,
        sqlite3.Error,
        sqlcipher3.Error,
        KeyError,
        TypeError,
        IndexError,
        AttributeError,
        OverflowError,
        ValueError,
        process_guard.MutationBlockedError,
    ) as exc:
        log.warning("Link recovery deferred (%s)", type(exc).__name__)
        return "blocked"
    log.info("Link recovery outcome=%s", outcome)
    return outcome
