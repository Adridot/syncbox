"""Reopen both databases across the commit boundary of a real duplicate merge."""

import hashlib
import json
import sqlite3
from contextlib import closing
from itertools import count
from pathlib import Path

import pytest
from pyrekordbox.db6 import database, tables
from pyrekordbox.db6.registry import RekordboxAgentRegistry
from sqlalchemy import event
from test_api import make_env, seed_source
from test_synthetic_collection import _CollectionSession, _engine, _seed_collection

from syncbox import api, appdb, link_recovery, rb, source_identity
from syncbox.safety import process_guard


class _Interruption(BaseException):
    """Simulate a stop outside the normal application exception handlers."""


@pytest.mark.parametrize("kind", ["library", "event", "duplicate"])
def test_each_detail_of_a_link_counts_and_the_look_of_a_night_does_not(tmp_path, kind):
    with closing(appdb.open_app_db(tmp_path / "app.db")) as conn:
        conn.execute("INSERT INTO sources (id, spotify_playlist_id, name) VALUES (1, 'p', 'P')")
        conn.execute("INSERT INTO library_tracks (id, source_id, spotify_track_id, content_id, status)"
                     " VALUES (1, 1, 's', '7', 'matched')")
        conn.execute("INSERT INTO events (id, name, slug, default_tag) VALUES (1, 'N', 'n', 'N')")
        conn.execute("INSERT INTO event_tracks (id, event_id, title, content_id, status)"
                     " VALUES (1, 1, 'T', '7', 'matched')")
        plan = {"kind": kind, "links": [[1, "7"]], "event": 1, "losers": ["7"]}
        state = lambda: link_recovery._local_state(conn, plan)  # noqa: E731
        before = state()
        assert any(before)
        tables = {"library": ["library_tracks"], "event": ["event_tracks"],
                  "duplicate": ["library_tracks", "event_tracks"]}[kind]
        for table in tables:
            for column in ("status", "content_id", "staging_file_path", "selected_local_path", "title",
                           *(["chosen_content_id"] if table == "event_tracks" else ["tags"])):
                conn.execute("SAVEPOINT one")
                conn.execute(f"UPDATE {table} SET {column} = 'ready'")
                assert state() != before, (table, column)
                conn.execute("ROLLBACK TO one")
        conn.execute("UPDATE event_tracks SET cover_url = 'https://i.scdn.co/a'")
        conn.execute("UPDATE events SET pinned = 1, held_on = '2026-12-31'")
        assert state() == before


class _MergeSession(_CollectionSession):
    """Run pyrekordbox's real update sequence logic on a disposable SQLite file."""

    def get_agent_registry(self, **filters):
        return self.query(tables.AgentRegistry).filter_by(**filters).one()

    def add(self, instance, **kwargs):
        super().add(instance, **kwargs)
        RekordboxAgentRegistry.on_create(instance)

    def commit(self):
        RekordboxAgentRegistry(self).autoincrement_local_update_count()
        super().commit()
        if self.info["stop"] == "after":
            raise _Interruption("after commit")


def _seed_merge(path, ids):
    _seed_collection(path, ids)
    (path.parent / "offline").mkdir()
    for name in ("1.wav", "2.wav"):
        (path.parent / "offline" / name).write_bytes(b"recording")
    with closing(sqlite3.connect(path)) as db, db:
        db.execute(
            "INSERT INTO agentRegistry (registry_id, int_1) VALUES ('localUpdateCount', 40)"
        )
        db.execute(
            "UPDATE djmdContent SET Title='Track', ISRC='USUS11100311', rb_local_usn=20"
        )
        db.execute("UPDATE djmdSongMyTag SET rb_local_usn=21")
        db.execute(
            "INSERT INTO djmdCue "
            "(ID, UUID, ContentID, rb_data_status, rb_local_deleted, rb_local_usn) "
            "VALUES ('30', 'cue', '1', 256, 0, 22)"
        )
        db.execute(
            "INSERT INTO djmdPlaylist "
            "(ID, UUID, Name, rb_data_status, rb_local_deleted, rb_local_usn) "
            "VALUES ('40', 'playlist', 'Set', 256, 0, 23)"
        )
        db.executemany(
            "INSERT INTO djmdSongPlaylist "
            "(ID, UUID, ContentID, PlaylistID, TrackNo, rb_data_status, "
            "rb_local_deleted, rb_local_usn) "
            "VALUES (?, ?, ?, '40', ?, 256, 0, ?)",
            [
                (str(n), f"link-{n}", cid, n, 23 + n)
                for n, cid in enumerate(("2", "1", "2"), 1)
            ],
        )


@pytest.fixture
def merge(tmp_path, monkeypatch):
    path = tmp_path / "master.db"
    ids = count(100)
    # pyrekordbox tracks changes at class scope. Isolate this test from all
    # other sessions, including any interrupted run that leaves a buffer.
    monkeypatch.setattr(RekordboxAgentRegistry, "__update_sequence__", [])
    monkeypatch.setattr(RekordboxAgentRegistry, "__update_history__", [])
    monkeypatch.setattr(RekordboxAgentRegistry, "__enabled__", True)
    with RekordboxAgentRegistry.disabled():
        _seed_merge(path, ids)

    def check_path(candidate):
        assert Path(candidate).resolve() == path.resolve()

    def read(candidate):
        check_path(candidate)
        return sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)

    def write(candidate):
        check_path(candidate)
        engine = _engine(path)
        if env.stop == "before":
            # The session's before_commit callbacks have already run.
            @event.listens_for(engine, "commit")
            def interrupt(connection):
                raise _Interruption("before commit")

        return _MergeSession(engine, info={"ids": ids, "stop": env.stop})

    monkeypatch.setattr(rb, "open_readonly", read)
    monkeypatch.setattr(api, "open_rekordbox", write)
    monkeypatch.setattr(process_guard, "assert_mutation_ready", check_path)
    env = make_env(tmp_path)
    env.deps._injected_cache = None
    env.stop = "after"
    try:
        seed_source(
            env.conn,
            [{"spotify_track_id": "x", "status": "matched", "content_id": "2"}],
        )
        env.conn.execute(
            "INSERT INTO events (id, name, slug, default_tag) VALUES (1, 'Set', 'set', 'Set')"
        )
        env.conn.execute(
            "INSERT INTO event_tracks (event_id, title, status, content_id, chosen_content_id) "
            "VALUES (1, 'Track', 'applied', '2', '2')"
        )
        preview = api.duplicates_list(env.deps, None, {})
        (group,) = preview["groups"]
        assert group["keeper"] == {"content_id": "1", "reason": "cues"}
        assert group["blocked_reason"] is None
        env.selection = {
            "keeper_content_id": "1",
            "loser_content_ids": ["2"],
            "fingerprint": [list(part) for part in preview["fingerprint"]],
        }
        yield env
    finally:
        env.client.close()
        env.conn.close()


def _links(conn):
    row = conn.execute(
        "SELECT l.content_id, e.content_id, e.chosen_content_id "
        "FROM library_tracks l CROSS JOIN event_tracks e"
    ).fetchone()
    return tuple(row)


def _interrupt(env):
    with pytest.raises(_Interruption, match=f"{env.stop} commit"):
        api.duplicates_resolve(env.deps, None, env.selection)
    env.conn.close()
    env.conn = appdb.connect(env.deps.app_db_path)
    assert _links(env.conn) == ("2", "2", "2")
    with closing(rb.open_readonly(env.db_file)) as db:
        rows = db.execute("SELECT ID, rb_local_deleted FROM djmdContent ORDER BY ID")
        assert rows.fetchall() == [("1", 0), ("2", int(env.stop == "after"))]
        (global_usn,) = db.execute(
            "SELECT int_1 FROM agentRegistry WHERE registry_id='localUpdateCount'"
        ).fetchone()
        if env.stop == "after":
            (row_usn,) = db.execute(
                "SELECT rb_local_usn FROM djmdContent WHERE ID='2'"
            ).fetchone()
            assert 40 < row_usn <= global_usn
            assert db.execute(
                "SELECT ContentID, TrackNo FROM djmdSongPlaylist "
                "WHERE rb_local_deleted=0 ORDER BY TrackNo"
            ).fetchall() == [("1", 1), ("1", 2), ("1", 3)]
            assert db.execute(
                "SELECT ContentID FROM djmdSongMyTag WHERE rb_local_deleted=0"
            ).fetchall() == [("1",)]
            assert db.execute("SELECT ContentID FROM djmdCue").fetchall() == [("1",)]
        else:
            assert global_usn == 40
    assert link_recovery.pending(env.conn)


def _recover(env):
    collection = env.db_file.read_bytes()
    result, env.reason = link_recovery.recover(env.conn, env.db_file, env.storage)
    assert not env.conn.in_transaction
    assert env.db_file.read_bytes() == collection
    return result


def test_repair_committed_merge_once(merge):
    _interrupt(merge)
    assert _recover(merge) == "repaired"
    assert _links(merge.conn) == ("1", "1", "1")
    assert not link_recovery.pending(merge.conn)
    assert _recover(merge) == "clean"
    assert _links(merge.conn) == ("1", "1", "1")


def test_discard_uncommitted_merge_without_moving_links(merge):
    merge.stop = "before"
    _interrupt(merge)
    assert _recover(merge) == "uncommitted"
    assert not link_recovery.pending(merge.conn)
    assert _recover(merge) == "clean"
    assert _links(merge.conn) == ("2", "2", "2")


def test_successful_merge_needs_no_repair(merge):
    merge.stop = None
    api.duplicates_resolve(merge.deps, None, merge.selection)
    assert _links(merge.conn) == ("1", "1", "1")
    assert _recover(merge) == "clean"


@pytest.mark.parametrize("table", ["library_tracks", "event_tracks"])
def test_merge_respects_explicit_file_choice(merge, table):
    merge.stop = None
    directory = merge.db_file.parent / "offline"
    selected = directory / "2.wav"
    signature = hashlib.sha256(selected.read_bytes()).hexdigest()
    merge.conn.execute(
        f"UPDATE {table} SET selected_local_path=?, selected_local_sha256=?",
        (str(selected), signature),
    )
    with pytest.raises(api.ConflictError, match="duplicate_selected_recording"):
        api.duplicates_resolve(merge.deps, None, merge.selection)
    assert _links(merge.conn) == ("2", "2", "2")
    assert not link_recovery.pending(merge.conn)
    # Choosing the keeper's actual file makes the merge consistent.
    merge.conn.execute(
        f"UPDATE {table} SET selected_local_path=?", (str(directory / "1.wav"),)
    )
    api.duplicates_resolve(merge.deps, None, merge.selection)
    assert _links(merge.conn) == ("1", "1", "1")


def test_missing_collection_commit_hook_never_publishes_links(merge, monkeypatch):
    monkeypatch.setattr(_MergeSession, "commit", lambda self: None)
    with pytest.raises(RuntimeError, match="did not report its link evidence"):
        api.duplicates_resolve(merge.deps, None, merge.selection)
    assert _links(merge.conn) == ("2", "2", "2")
    assert not link_recovery.pending(merge.conn)


def test_merge_rejects_lost_update_tracking(merge, monkeypatch):
    merge.stop = None
    monkeypatch.setattr(
        RekordboxAgentRegistry, "autoincrement_local_update_count", lambda self: None
    )
    with pytest.raises(ValueError, match="update sequence"):
        api.duplicates_resolve(merge.deps, None, merge.selection)
    assert not link_recovery.pending(merge.conn)
    assert _links(merge.conn) == ("2", "2", "2")
    with closing(rb.open_readonly(merge.db_file)) as db:
        assert db.execute(
            "SELECT SUM(rb_local_deleted) FROM djmdContent"
        ).fetchone() == (0,)


def test_incomplete_playlist_move_cannot_become_expected_evidence(merge):
    with closing(sqlite3.connect(merge.db_file)) as db, db:
        db.execute(
            "CREATE TRIGGER shift_link AFTER INSERT ON djmdSongPlaylist "
            "WHEN NEW.TrackNo = 3 BEGIN "
            "UPDATE djmdSongPlaylist SET TrackNo=4 WHERE ID=NEW.ID; END"
        )
    preview = api.duplicates_list(merge.deps, None, {})
    merge.selection["fingerprint"] = [list(part) for part in preview["fingerprint"]]
    with pytest.raises(ValueError, match="Incomplete duplicate merge"):
        api.duplicates_resolve(merge.deps, None, merge.selection)
    assert not link_recovery.pending(merge.conn)
    assert _links(merge.conn) == ("2", "2", "2")


def test_link_write_skips_the_post_commit_xml_writer(merge, monkeypatch):
    merge.stop = None
    monkeypatch.setattr(_MergeSession, "playlist_xml", object())
    original = _MergeSession.commit

    def commit(session):
        original(session)
        assert session.playlist_xml is None

    monkeypatch.setattr(_MergeSession, "commit", commit)
    api.duplicates_resolve(merge.deps, None, merge.selection)
    assert _recover(merge) == "clean"


def test_real_pyrekordbox_commit_on_disposable_plain_collection(merge, monkeypatch):
    """Run the dependency's actual commit sequence without any installed library."""
    monkeypatch.setattr(database, "get_config", lambda *args: {})
    monkeypatch.setattr(database, "get_rekordbox_pid", lambda: None)

    def open_collection(path):
        assert Path(path) == merge.db_file
        writer = database.Rekordbox6Database(path=path, unlock=False)

        @event.listens_for(writer.session, "after_commit")
        def stop_after_commit(session):
            raise _Interruption("after commit")

        return writer

    monkeypatch.setattr(api, "open_rekordbox", open_collection)
    _interrupt(merge)
    assert _recover(merge) == "repaired"
    assert _links(merge.conn) == ("1", "1", "1")
    assert _recover(merge) == "clean"


def test_unwritable_intent_prevents_both_commits(merge):
    merge.stop = None
    collection = merge.db_file.read_bytes()
    merge.conn.execute(
        "CREATE TRIGGER stop_intent BEFORE INSERT ON pending_links "
        "BEGIN SELECT RAISE(ABORT, 'intent failed'); END"
    )
    with pytest.raises(sqlite3.IntegrityError, match="intent failed"):
        api.duplicates_resolve(merge.deps, None, merge.selection)
    assert not merge.conn.in_transaction
    assert not link_recovery.pending(merge.conn)
    assert _links(merge.conn) == ("2", "2", "2")
    assert merge.db_file.read_bytes() == collection


@pytest.mark.parametrize(
    "change",
    [
        pytest.param(
            "UPDATE djmdContent SET UUID='reused' WHERE ID='1'", id="keeper-id-reused"
        ),
        pytest.param("DELETE FROM djmdContent WHERE ID='2'", id="missing-loser"),
        pytest.param(
            "UPDATE djmdContent SET rb_local_usn=19 WHERE ID='2'", id="changed-usn"
        ),
        pytest.param(
            "UPDATE agentRegistry SET int_1=int_1+1 WHERE registry_id='localUpdateCount'",
            id="changed-global-usn",
        ),
        pytest.param(
            "UPDATE djmdContent SET rb_data_status=256 WHERE ID='2'", id="loser-status"
        ),
        pytest.param("DELETE FROM djmdCue WHERE ContentID='1'", id="missing-cue"),
        pytest.param("DELETE FROM djmdSongMyTag WHERE ContentID='1'", id="missing-tag"),
        pytest.param(
            "UPDATE djmdPlaylist SET UUID='reused' WHERE ID='40'",
            id="playlist-id-reused",
        ),
        pytest.param(
            "UPDATE djmdSongPlaylist SET TrackNo=2 WHERE rb_local_deleted=0 AND TrackNo=3",
            id="repeated-position",
        ),
        pytest.param(
            "DELETE FROM djmdSongPlaylist WHERE rb_local_deleted=0 AND TrackNo=1",
            id="missing-first-repetition",
        ),
    ],
)
def test_changed_collection_evidence_blocks_repair(merge, change):
    _interrupt(merge)
    with closing(sqlite3.connect(merge.db_file)) as db, db:
        assert db.execute(change).rowcount == 1
    assert _recover(merge) == "blocked"
    assert merge.reason == "collection_changed"
    assert link_recovery.pending(merge.conn)
    assert _links(merge.conn) == ("2", "2", "2")


@pytest.mark.parametrize("change", ["audio", "database", "journal", "manual-choice"])
def test_changed_file_or_intent_blocks_repair(merge, change):
    _interrupt(merge)
    if change == "audio":
        path = merge.db_file.parent / "offline" / "1.wav"
        path.rename(path.with_suffix(".offline"))
        path.write_bytes(b"recording")  # Same name, same size, different file.
    elif change == "database":
        original = merge.db_file.with_suffix(".offline")
        merge.db_file.rename(original)
        merge.db_file.write_bytes(original.read_bytes())
    elif change == "journal":
        payload = json.loads(
            merge.conn.execute("SELECT payload FROM pending_links").fetchone()[0]
        )
        payload["record"]["plan"]["keeper"] = "2"
        merge.conn.execute("UPDATE pending_links SET payload=?", (json.dumps(payload),))
    else:
        merge.conn.execute("UPDATE event_tracks SET chosen_content_id='3'")
    expected = _links(merge.conn)
    assert _recover(merge) == "blocked"
    assert merge.reason == {"audio": "audio_changed", "database": "database_replaced",
                            "journal": "unreadable", "manual-choice": "links_changed"}[change]
    assert link_recovery.pending(merge.conn)
    assert _links(merge.conn) == expected


@pytest.mark.parametrize("failure", ["RAISE(ABORT, 'update failed')", "RAISE(IGNORE)"])
def test_failed_repair_is_atomic_and_retryable(merge, failure):
    _interrupt(merge)
    merge.conn.execute(
        "CREATE TRIGGER stop_repair BEFORE UPDATE OF chosen_content_id ON event_tracks "
        f"BEGIN SELECT {failure}; END"
    )
    assert _recover(merge) == "blocked"
    assert link_recovery.pending(merge.conn)
    assert _links(merge.conn) == ("2", "2", "2")
    merge.conn.execute("DROP TRIGGER stop_repair")
    assert _recover(merge) == "repaired"
    assert not link_recovery.pending(merge.conn)
    assert _links(merge.conn) == ("1", "1", "1")


def test_retry_when_the_original_recording_returns(merge):
    _interrupt(merge)
    recording = merge.db_file.parent / "offline" / "1.wav"
    offline = recording.rename(recording.with_suffix(".offline"))
    assert _recover(merge) == "blocked"
    assert merge.reason == "audio_unavailable"
    assert link_recovery.pending(merge.conn)
    assert _links(merge.conn) == ("2", "2", "2")
    offline.rename(recording)
    assert _recover(merge) == "repaired"
    assert not link_recovery.pending(merge.conn)
    assert _links(merge.conn) == ("1", "1", "1")


def test_the_same_drive_plugged_back_in_is_recognised(merge, monkeypatch):
    """macOS gives a volume another number each time it is mounted."""
    _interrupt(merge)
    real = (link_recovery._database, source_identity.file_identity)

    def renumbered(read, at):
        def call(path):
            found = read(path)
            return found and [*found[:at], found[at] + 4, *found[at + 1 :]]
        return call

    monkeypatch.setattr(link_recovery, "_database", renumbered(real[0], 1))
    monkeypatch.setattr(source_identity, "file_identity", renumbered(real[1], 0))
    assert _recover(merge) == "repaired"
    assert _links(merge.conn) == ("1", "1", "1")


def test_the_interrupted_operation_is_described_and_its_outcome_kept(merge, monkeypatch):
    _interrupt(merge)
    merge.deps.conn, merge.deps.settings = merge.conn, api.Settings(merge.conn)
    monkeypatch.setattr(process_guard, "is_rekordbox_running", lambda: False)
    status = lambda: api.status_get(merge.deps, None, {}).get("link_recovery")  # noqa: E731
    assert (status()["state"], status()["kind"], status()["tracks"]) == ("pending", "duplicate", 2)
    recording = merge.db_file.parent / "offline" / "1.wav"
    offline = recording.rename(recording.with_suffix(".offline"))
    assert api.recover_links(merge.deps) == "blocked"
    assert (status()["state"], status()["reason"]) == ("blocked", "audio_unavailable")
    offline.rename(recording)
    assert api.recover_links(merge.deps) == "repaired"
    assert (status()["state"], status()["reason"]) == ("repaired", None)
    assert status()["at"]
    assert api.recover_links(merge.deps) == "clean"  # and the outcome is still told
    assert status()["state"] == "repaired"


def _answer(env, **choices):
    env.deps.conn, env.deps.settings = env.conn, api.Settings(env.conn)
    token = api.doctor_links_review(env.deps, None, {})["token"]
    return api.doctor_links_accept(env.deps, None, {"token": token, "choices": choices})


@pytest.mark.parametrize("right", [True, False])
def test_a_merge_nobody_can_prove_is_settled_by_the_user(merge, monkeypatch, right):
    _interrupt(merge)
    merge.deps.conn, merge.deps.settings = merge.conn, api.Settings(merge.conn)
    monkeypatch.setattr(process_guard, "is_rekordbox_running", lambda: False)
    with closing(sqlite3.connect(merge.db_file)) as db, db:
        db.execute("UPDATE agentRegistry SET int_1 = int_1 + 1")  # any later edit
    assert _recover(merge) == "blocked"
    assert merge.reason == "collection_changed"
    seen = api.doctor_links_review(merge.deps, None, {})
    assert [(row["id"], row["state"]) for row in seen["rows"]] == [("2", "applied")]
    assert seen["keeper"]["file"] == "1.wav"
    collection = merge.db_file.read_bytes()
    assert _answer(merge, **{"2": right}) == {"status": "accepted"}
    assert merge.db_file.read_bytes() == collection
    assert _links(merge.conn) == (("1",) * 3 if right else ("2",) * 3)
    assert not link_recovery.pending(merge.conn)


def test_a_copy_put_back_in_rekordbox_cannot_be_called_replaced(merge, monkeypatch):
    _interrupt(merge)
    monkeypatch.setattr(process_guard, "is_rekordbox_running", lambda: False)
    with closing(sqlite3.connect(merge.db_file)) as db, db:
        db.execute("UPDATE djmdContent SET rb_local_deleted = 0")
    with pytest.raises(ValueError, match="possible answer"):
        _answer(merge, **{"2": True})
    assert link_recovery.pending(merge.conn)
    assert _answer(merge, **{"2": False}) == {"status": "accepted"}
    assert _links(merge.conn) == ("2", "2", "2")


def test_a_proof_is_preferred_to_an_answer(merge, monkeypatch):
    _interrupt(merge)
    monkeypatch.setattr(process_guard, "is_rekordbox_running", lambda: False)
    assert _answer(merge, **{"2": False}) == {"status": "repaired"}
    assert _links(merge.conn) == ("1", "1", "1")


def test_a_merge_whose_kept_copy_is_gone_cannot_be_accepted(merge, monkeypatch):
    _interrupt(merge)
    monkeypatch.setattr(process_guard, "is_rekordbox_running", lambda: False)
    with closing(sqlite3.connect(merge.db_file)) as db, db:
        db.execute("UPDATE djmdContent SET rb_local_deleted = 1")
    merge.deps.conn, merge.deps.settings = merge.conn, api.Settings(merge.conn)
    seen = api.doctor_links_review(merge.deps, None, {})
    assert [row["state"] for row in seen["rows"]] == ["absent"]
    with pytest.raises(ValueError, match="possible answer"):
        _answer(merge, **{"2": True})
    assert _links(merge.conn) == ("2", "2", "2")


def test_a_write_that_never_arrived_is_told_as_such(merge, monkeypatch):
    merge.stop = "before"
    _interrupt(merge)
    merge.deps.conn, merge.deps.settings = merge.conn, api.Settings(merge.conn)
    monkeypatch.setattr(process_guard, "is_rekordbox_running", lambda: False)
    assert api.recover_links(merge.deps) == "uncommitted"
    told = api.status_get(merge.deps, None, {})
    assert "link_recovery_pending" not in told
    assert (told["link_recovery"]["state"], told["link_recovery"]["kind"]) == ("uncommitted", "duplicate")
