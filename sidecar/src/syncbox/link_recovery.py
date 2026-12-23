"""Publish Syncbox links once after a separately committed collection write.

The durable intent lives in the app DB. Recovery reads the collection through
an independent connection and never replays a Rekordbox operation.
"""

import hashlib
import json
import logging
import sqlite3
import traceback
from collections import Counter
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

import sqlcipher3
from sqlalchemy import event

from syncbox import rb, rb_write, repos, source_identity
from syncbox.safety import process_guard
from syncbox.safety.mutate import StaleSnapshotError, fingerprint
from syncbox.safety.paths import resolve_stored_path
from syncbox.safety.statuses import RB_DATA_STATUS_SOFT_DELETED

log = logging.getLogger(__name__)


# sending an event, and taking tracks out of one
_EVENT_KINDS = ("event", "removal")


class LinkRecoveryRequired(RuntimeError):
    """The collection and application databases require reconciliation."""


class Blocked(ValueError):
    """The outcome cannot be proven. Its text is the reason code for the UI."""


def pending(conn):
    return conn.execute("SELECT 1 FROM pending_links LIMIT 1").fetchone() is not None


def describe(conn):
    """What the interrupted write was about, for the user. Never fails: a journal
    that cannot be read still has to be reported."""
    known = {"kind": None, "at": None, "event_id": None, "name": None, "tracks": 0,
             "track_ids": [], "titles": []}
    try:
        (payload,) = conn.execute("SELECT payload FROM pending_links WHERE id=1").fetchone()
        record = json.loads(payload)["record"]
        plan = record["plan"]
        known |= {"kind": plan["kind"], "at": record.get("at")}
        if plan["kind"] == "duplicate":
            return {**known, "tracks": len(_targets(plan))}
        ids = [row for row, _ in plan["links"]]
        table = "library_tracks" if plan["kind"] == "library" else "event_tracks"
        titles = [title for (title,) in conn.execute(
            f"SELECT title FROM {table} WHERE id IN ({','.join('?' for _ in ids[:5])}) ORDER BY id",
            ids[:5],
        )]
        known |= {"tracks": len(ids), "track_ids": ids, "titles": titles}
        if plan["kind"] in _EVENT_KINDS:
            (name,) = conn.execute("SELECT name FROM events WHERE id=?", (plan["event"],)).fetchone()
            known |= {"event_id": plan["event"], "name": name}
    except (sqlite3.Error, ValueError, TypeError, KeyError, AttributeError):
        pass  # the status is polled: the check itself logs why, once
    return known


def where(exc):
    """The cause of a failure for the log. Never its message, which can quote a
    path or a title."""
    exc = exc.__cause__ or exc
    last = "".join(
        f" {Path(frame.filename).name}:{frame.lineno}"
        for frame in traceback.extract_tb(exc.__traceback__)[-1:]
    )
    return f"{type(exc).__name__}{last}"


def _digest(value):
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(encoded.encode()).hexdigest()


def _targets(plan):
    if plan["kind"] == "duplicate":
        return [plan["keeper"], *plan["losers"]]
    if plan["kind"] == "removal":
        # not the links: a track can leave without its entry being touched
        return sorted(content for content, _ in plan["entries"])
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
    if plan["kind"] not in _EVENT_KINDS:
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


def _event_playlist(state, plan):
    """Is the smart playlist of the event there, as it was sent?"""
    smartlist = rb_write.smartlist_payload(plan["playlist"], plan["tag"])
    return any(
        row[0] == plan["playlist"] and row[-2:] == [4, smartlist]
        for row in _active(state["playlist"])
    )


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
    if plan["kind"] == "removal":
        gone = {row[0] for row in after["djmdContent"] if int(row[2] or 0)}
        if gone != {content for content, deleted in plan["entries"] if deleted} or any(
            (content, plan["tag"]) in tags for content, _ in plan["entries"]
        ):
            raise ValueError("Incomplete removal")
        return
    expected = plan.get("memberships", [])
    if plan["kind"] == "event":
        expected = [(content, plan["tag"]) for _, content in plan["links"]]
        if not _event_playlist(after, plan):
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
    if plan["kind"] == "removal":
        return []  # nothing is linked: taking a track out needs no audio to be there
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
        if not identity:
            raise Blocked("audio_unavailable")
        if plan["kind"] == "duplicate" and identity[1:] != plan["keeper_identity"][1:]:
            raise Blocked("audio_changed")
        identities.append([content, str(path), *identity])
    return identities


def _database(path):
    resolved = Path(path).resolve(strict=True)
    info = resolved.stat()
    return [str(resolved), info.st_dev, info.st_ino]


# macOS numbers the volumes as they are mounted: the same drive, plugged back in,
# has another st_dev. A collection moved on its disk has another path. The inode
# still tells a file from its replacement, and the rows are compared one by one.
def _same_database(one, other):
    return one[2] == other[2]


def is_where_written(conn, db_path):
    """False when the pending write went to another file than this one."""
    try:
        return _same_database(_journal(conn)["database"], _database(db_path))
    except OSError:
        return False
    except Blocked:
        return True


def _same_files(ones, others):
    return [[*one[:2], *one[3:]] for one in ones] == [[*one[:2], *one[3:]] for one in others]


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
    elif plan["kind"] == "removal":
        # The staged path stays: a file that was not trashed is never adopted back.
        updated = conn.executemany(
            "UPDATE event_tracks SET status='removed', content_id=NULL, prior_status=NULL, updated_at=? "
            "WHERE id=? AND event_id=?",
            [(plan["now"], row, plan["event"]) for row, _ in plan["links"]],
        )
        if updated.rowcount != len(plan["links"]):
            raise sqlite3.IntegrityError("Incomplete removal")
        conn.execute("UPDATE events SET status=? WHERE id=?", (plan["status"], plan["event"]))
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
        def capture(session):
            session.flush()
            execute = session.connection().exec_driver_sql
            after = _collection(execute, self.plan)
            before = _snapshot(db_path, self.plan)
            _verify_effects(before, after, self.plan)
            record = {
                "version": 1,
                "at": datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S"),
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


def _journal(conn):
    """The record of the pending operation, exactly as it was written."""
    try:
        payload = json.loads(
            conn.execute("SELECT payload FROM pending_links WHERE id=1").fetchone()[0]
        )
        record = payload["record"]
        known = record["version"] == 1 and record["plan"]
        intact = _digest(record) == payload["checksum"]
    except (ValueError, KeyError, TypeError) as exc:
        raise Blocked("unreadable") from exc
    if not known:
        raise Blocked("unreadable")
    if not intact:
        raise Blocked("unreadable")
    return record


def _outcome(conn, db_path, storage_root):
    """Settle the pending operation inside the caller's transaction."""
    record = _journal(conn)
    plan = record["plan"]
    try:
        found = _database(db_path)
    except OSError as exc:
        raise Blocked("database_unavailable") from exc
    if not _same_database(record["database"], found):
        raise Blocked("database_replaced")
    if _digest(_local_state(conn, plan)) != record["local"]:
        raise Blocked("links_changed")
    start = fingerprint(db_path)
    state = _snapshot(db_path, plan)
    actual = _digest(state)
    if actual == record["after"]:
        try:
            files = _files(state, plan, storage_root)
        except OSError as exc:
            raise Blocked("audio_unavailable") from exc
        if not _same_files(files, record["files"]):
            raise Blocked("audio_changed")
        outcome = "repaired"
    elif actual == record["before"]:
        outcome = "uncommitted"
    else:
        raise Blocked("collection_changed")
    process_guard.assert_mutation_ready(db_path)
    if start != fingerprint(db_path) or not _same_database(record["database"], _database(db_path)):
        raise Blocked("collection_changed")
    if outcome == "repaired":
        _publish(conn, plan)
    _clear(conn)
    return outcome


def recover(conn, db_path, storage_root):
    """Return the outcome (clean, repaired, uncommitted or blocked) and, when it
    is blocked, why. Never write to the collection."""
    if not pending(conn):
        return "clean", None
    try:
        if conn.in_transaction:
            raise Blocked("unreadable")
        if not db_path or not storage_root:
            raise Blocked("database_unavailable")
        process_guard.assert_mutation_ready(db_path)
        with repos.transaction(conn):
            outcome = _outcome(conn, db_path, storage_root)
    except (
        Blocked,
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
        if isinstance(exc, Blocked):
            reason = str(exc)
        elif isinstance(exc, process_guard.MutationBlockedError):
            reason = "rekordbox_open"
        elif isinstance(exc, FileNotFoundError):
            reason = "database_unavailable"
        else:
            reason = "unreadable"
        log.warning("Link recovery deferred (%s, %s)", reason, where(exc))
        return "blocked", reason
    return outcome, None


def review(conn, db_path, storage_root):
    """What the collection holds now for each track of the pending operation.

    For a user who has to decide because the outcome cannot be proven any more.
    ``state`` is what can be read, not who did it; only "applied" can be linked.
    An event without its playlist has none: sent again, they bring it back.
    ``token`` stands for everything shown: accept() refuses any other state.
    """
    record = _journal(conn)
    plan = record["plan"]
    with closing(rb.open_readonly(db_path)) as db:
        db.execute("BEGIN")
        state = _collection(db.execute, plan)
        found = {
            str(row[0]): row
            for row in _rows(
                db.execute,
                "SELECT c.ID, c.Title, a.Name, c.FolderPath, c.Length, c.rb_local_deleted "
                "FROM djmdContent c LEFT JOIN djmdArtist a ON a.ID = c.ArtistID "
                "WHERE c.ID IN ({ids}) ORDER BY c.ID",
                _targets(plan),
            )
        }

    def shown(content):
        if content not in found:
            return None
        _, title, artist, raw, seconds, _ = found[content]
        path = resolve_stored_path(raw, storage_root) if raw else None
        return {
            "title": title, "artist": artist, "file": Path(raw).name if raw else None,
            "duration_ms": seconds * 1000 if seconds else None,
            "file_missing": source_identity.file_identity(path) is None,
        }

    def active(content):
        return content in found and not int(found[content][-1] or 0)

    rows = []
    if plan["kind"] == "duplicate":
        kept = active(plan["keeper"])
        rows = [
            {
                "id": loser, "title": None, "artist": None, "duration_ms": None,
                "state": "present" if active(loser) else "applied" if kept else "absent",
                "found": shown(loser),
            }
            for loser in plan["losers"]
        ]
    else:
        table, done = {
            "event": ("event_tracks", "applied"), "library": ("library_tracks", "imported"),
            "removal": ("event_tracks", "removed"),
        }[plan["kind"]]
        local = {
            row[0]: row
            for row in _rows(
                conn.execute,
                f"SELECT id, title, artist, duration_ms, status, content_id FROM {table} "
                "WHERE id IN ({ids})",
                [row for row, _ in plan["links"]],
            )
        }
        live = {row[0] for row in _active(state["tags"])}
        tags = {(row[-2], row[-1]) for row in _active(state["djmdSongMyTag"]) if row[-1] in live}
        listed = plan["kind"] != "event" or _event_playlist(state, plan)
        touched = {content for content, _ in plan.get("entries", [])}
        for row, content in plan["links"]:
            _, title, artist, duration, status, linked = local.get(row, [None] * 6)
            if plan["kind"] == "removal":
                # Rekordbox still has it for this event, or let it go
                kept = content in touched and active(content) and (content, plan["tag"]) in tags
                rows.append({
                    "id": str(row), "title": title, "artist": artist, "duration_ms": duration,
                    "state": (
                        "changed" if status is None or linked not in (None, "", content)
                        else "present" if kept else "applied"
                    ),
                    "found": shown(content) if content in touched and active(content) else None,
                })
                continue
            expected = (
                {(content, plan["tag"])} if plan["kind"] == "event"
                else {tuple(pair) for pair in plan["memberships"] if pair[0] == content}
            )
            rows.append({
                "id": str(row), "title": title, "artist": artist, "duration_ms": duration,
                "state": (
                    # matched or sent to something else since: not this link's track any more
                    "changed" if status not in ("matched", "ready", done) or linked not in (None, "", content)
                    else "absent" if not active(content)
                    else "untagged" if not expected <= tags
                    else "unlisted" if not listed
                    else "applied"
                ),
                "found": shown(content) if active(content) else None,
            })
    return {
        "kind": plan["kind"],
        "keeper": shown(plan["keeper"]) if plan["kind"] == "duplicate" else None,
        "rows": rows,
        "token": _digest([_digest(record), rows, _local_state(conn, plan), state]),
    }


def accept(conn, db_path, storage_root, token, choices):
    """Close an operation nobody can prove, on the word of the user: link the
    tracks they recognized, leave the others as they are. Returns how many of
    each. Only the application database is written."""
    process_guard.assert_mutation_ready(db_path)
    start = fingerprint(db_path)
    with repos.transaction(conn):
        now = review(conn, db_path, storage_root)
        if now["token"] != token:
            raise StaleSnapshotError("The tracks changed since they were reviewed.")
        if set(choices) != {row["id"] for row in now["rows"]} or any(
            type(choice) is not bool or (choice and row["state"] != "applied")
            for row in now["rows"] for choice in [choices[row["id"]]]
        ):
            raise ValueError("each track needs one possible answer")
        plan = dict(_journal(conn)["plan"])
        kept = {row for row, choice in choices.items() if choice}
        if plan["kind"] == "duplicate":
            plan["losers"] = [loser for loser in plan["losers"] if loser in kept]
        else:
            plan["links"] = [link for link in plan["links"] if str(link[0]) in kept]
        if kept and plan["kind"] in _EVENT_KINDS:
            from syncbox.events_service import (  # it imports this module
                APPLIED_EVENT_STATUSES,
                recompute_event_status,
            )

            linked = {row for row, _ in plan["links"]}
            settled = "applied" if plan["kind"] == "event" else "removed"
            if plan["kind"] == "event" or plan["status"] in APPLIED_EVENT_STATUSES:
                plan["status"] = recompute_event_status(
                    settled if row in linked else status
                    for row, status in conn.execute(
                        "SELECT id, status FROM event_tracks WHERE event_id=?", (plan["event"],)
                    )
                )
        if kept:
            _publish(conn, plan)
        _clear(conn)
        process_guard.assert_mutation_ready(db_path)
        if start != fingerprint(db_path):
            raise StaleSnapshotError("The collection changed while it was being accepted.")
    return len(kept), len(choices) - len(kept)
