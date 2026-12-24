"""Offline checks for edition conflicts, explicit choices and removable media."""

import hashlib
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from test_api import make_env, rb_row

from syncbox import (
    api,
    events_service,
    library_service,
    matching,
    missing_service,
    rb_write,
    repos,
    source_identity,
    sync,
)
from syncbox.safety.mutate import StaleSnapshotError

ISRC = "FRABC2600001"
RADIO = {"title": "Atmosphere (Radio Edit)", "artist": "Act", "duration_ms": 130_000}
EXTENDED = {
    "content_id": "1",
    "title": "Atmosphere (Extended Mix)",
    "artist": "Act",
    "duration_ms": 275_000,
}


@pytest.fixture
def env(tmp_path):
    app = make_env(tmp_path)
    try:
        yield app
    finally:
        app.client.close()
        app.conn.close()


@pytest.mark.parametrize(
    "first, second",
    [
        (RADIO, EXTENDED),
        (RADIO, dict(EXTENDED, duration_ms=130_000)),
        (dict(RADIO, title="Song [A Remix]"), dict(EXTENDED, title="Song [B Remix]")),
        (
            dict(RADIO, title="Song - Radio Edit"),
            dict(EXTENDED, title="Song - Extended Mix"),
        ),
    ],
)
def test_edition_conflicts_block_matching_and_reuse(first, second):
    for code in (None, ISRC):
        track, candidate = dict(first, isrc=code), dict(second, isrc=code)
        assert matching.match(track, [candidate]).status == "missing"
        assert matching.find_recording(track, [candidate]) is None
        assert matching.score_candidates(track, [candidate])[0][0] == 0


def test_normalization_keeps_distinct_names_and_requires_real_evidence():
    assert matching.similarity(None, None) == 0
    assert matching.similarity("微風", "中国") == 0
    assert matching.similarity("宇多田ヒカル", "宇多田ヒカル") == 100
    assert matching.similarity("Beyoncé", "Beyonce") == 100
    assert matching.similarity("ガ", "カ") < 100
    assert (
        matching.match(RADIO, [dict(RADIO, duration_ms=270_000, content_id="x")]).status
        == "missing"
    )
    assert (
        matching.find_recording(
            dict(RADIO, isrc=ISRC),
            [dict(RADIO, isrc="fr-abc-26-00001", content_id="x")],
        )
        == "x"
    )


@pytest.mark.parametrize(
    "unavailable", [{"file_missing": True}, {"spotify_track_id": "stream"}]
)
def test_unavailable_audio_cannot_be_chosen_even_by_id(env, unavailable):
    repos.add_source(env.conn, "A" * 22)
    repos.replace_source_tracks(
        env.conn, 1, [dict(RADIO, spotify_track_id="x", status="missing")]
    )
    env.cache.rows = [rb_row("1", **RADIO, **unavailable)]
    assert not matching.score_candidates(RADIO, env.cache.rows)
    result = env.client.post("/api/library/tracks/1/match", json={"content_id": "1"})
    assert result.status_code == 404
    assert repos.get_track(env.conn, 1)["content_id"] is None
    (row,) = sync.sync_source(
        [], [dict(RADIO, spotify_track_id="x")], env.cache.rows, []
    )
    assert row["status"] == "missing"


def test_disappearing_manual_selection_is_not_rematched_on_the_next_sync():
    previous = {
        "spotify_track_id": "x",
        "status": "matched",
        "match_method": "manual",
        "content_id": "chosen",
        "tags": [],
    }
    for _ in range(2):
        (previous,) = sync.sync_source(
            [previous],
            [dict(RADIO, spotify_track_id="x")],
            [dict(RADIO, content_id="other")],
            [],
        )
        assert previous["status"] == "missing"
        assert previous["match_method"] == "manual" and previous["content_id"] is None


def test_homonyms_are_refused_before_directory_creation_and_on_rename(env):
    first = events_service.create_event(env.conn, env.storage, "Café")
    parent = Path(first["staging_dir"]).parent
    with pytest.raises(ValueError, match="already in use"):
        events_service.create_event(env.conn, env.storage, " CAFE\u0301 ")
    assert list(parent.iterdir()) == [Path(first["staging_dir"])]
    second = events_service.create_event(env.conn, env.storage, "Other")
    result = env.client.patch(f"/api/events/{second['id']}", json={"name": "Café"})
    assert result.status_code == 400
    assert events_service.get_event(env.conn, second["id"])["default_tag"] == "Other"
    env.conn.execute(
        "UPDATE events SET default_tag = 'Café' WHERE id = ?", (second["id"],)
    )
    with pytest.raises(ValueError, match="already in use"):
        events_service.apply_event(
            env.conn, "unused", "unused", env.cache, env.storage, first
        )


@pytest.mark.parametrize("scope", ["library", "event"])
@pytest.mark.parametrize(
    "case", ["missing", "stream", "volume_removed", "replaced_selection", "selected"]
)
def test_apply_validates_audio_before_any_write(env, monkeypatch, scope, case):
    conn = env.conn
    chosen = env.storage / "selected.mp3"
    chosen.write_bytes(b"selected")
    other = env.storage / "same-code.mp3"
    other.write_bytes(b"alternative")
    selected = case in ("selected", "replaced_selection")
    env.cache.rows = [
        rb_row(
            "other",
            **RADIO,
            isrc=ISRC,
            file_path=str(other),
            resolved_path=str(other),
            spotify_track_id="s" if case == "stream" else None,
        )
    ]
    if case == "missing":
        env.cache.rows.clear()
    if case == "volume_removed":
        other.unlink()
    if scope == "event":
        service = events_service
        event = events_service.create_event(conn, env.storage, "Night")
        events_service.add_track(conn, event, title=RADIO["title"])
        conn.execute(
            "UPDATE event_tracks SET isrc = ?, status = ?, content_id = 'other'",
            (ISRC, "missing" if selected else "matched"),
        )
        owner = event
        for name in (
            "find_or_create_mytag",
            "ensure_playlist_folder",
            "create_or_repair_smart_playlist",
        ):
            monkeypatch.setattr(service, name, lambda *args: SimpleNamespace(ID="1"))
        monkeypatch.setattr(service, "tag_content", Mock())
        apply = service.apply_event
    else:
        service = library_service
        repos.add_source(conn, "A" * 22)
        repos.replace_source_tracks(
            conn,
            1,
            [
                dict(
                    RADIO,
                    spotify_track_id="x",
                    isrc=ISRC,
                    status="missing" if selected else "matched",
                    content_id="other",
                ),
            ],
        )
        owner = [1]
        monkeypatch.setattr(service, "library_tag_ids", lambda *args: {})
        monkeypatch.setattr(service, "apply_tag_delta", Mock())
        apply = service.apply_to_rekordbox
    if selected:
        row = missing_service.set_missing_status(
            conn,
            scope,
            1,
            "relinked",
            path=chosen,
            sha256=hashlib.sha256(chosen.read_bytes()).hexdigest(),
        )
        assert row["content_id"] is None
        if case == "replaced_selection":
            chosen.write_bytes(b"replacement")
    write = Mock(return_value=nullcontext(None))
    monkeypatch.setattr(service, "mutate", write)
    monkeypatch.setattr(rb_write, "find_active_content_by_path", lambda *args: None)
    add = Mock(return_value=SimpleNamespace(ID="mine"))
    monkeypatch.setattr(rb_write, "add_content", add)
    args = conn, env.storage / "master.db", env.storage / "backups", env.cache, env.storage, owner
    if scope == "event" and case != "selected":
        # an event is sent whole or not at all; the library reports what it left
        with pytest.raises(StaleSnapshotError):
            apply(*args)
    else:
        result = apply(*args)
    row = (
        repos.get_track(conn, 1)
        if scope == "library"
        else events_service.list_event_tracks(conn, 1)[0]
    )
    if case == "selected":
        assert row["content_id"] == "mine" and row["selected_local_path"] == str(chosen)
        assert add.call_args.args[1] == str(chosen)
    else:
        assert row["status"] == "missing" and row["content_id"] is None
        if scope == "library":
            assert result["reclassified_missing"] == [1]
        write.assert_not_called()


@pytest.mark.parametrize(
    "change", ["compatible", "manual_choice", "manual_donor", "different_version"]
)
def test_staged_file_reuse_applies_the_same_recording_rules(env, change):
    for key in "AB":
        repos.add_source(env.conn, key * 22)
    audio = env.storage / "first.wav"
    audio.write_bytes(b"audio")
    donor = dict(
        RADIO,
        spotify_track_id="x",
        isrc=ISRC,
        staging_file_path=str(audio),
        status="imported",
        content_id="123",
    )
    other = dict(RADIO, spotify_track_id="y", isrc=ISRC, status="missing")
    if change == "different_version":
        other.update(title="Other recording", duration_ms=300_000)
    if change == "manual_choice":
        other["match_method"] = "manual"
    if change == "manual_donor":
        donor["match_method"] = "manual"
    repos.replace_source_tracks(env.conn, 1, [donor])
    repos.replace_source_tracks(env.conn, 2, [other])
    result = api._twin_file(
        env.conn,
        {"scope": "library", "isrc": ISRC, "deezer_track_id": None, "ref": "2"},
    )
    if change == "compatible":
        assert result["path"] == str(audio)
    else:
        assert result is None


def test_volume_disappearing_during_backup_aborts_the_whole_write(env, monkeypatch):
    from contextlib import contextmanager


    audio = env.storage / "music.mp3"
    audio.write_bytes(b"fixture")
    env.cache.rows = [rb_row("1", resolved_path=str(audio))]
    repos.add_source(env.conn, "A" * 22)
    repos.replace_source_tracks(
        env.conn,
        1,
        [dict(RADIO, spotify_track_id="x", status="matched", content_id="1")],
    )

    @contextmanager
    def disconnect_volume(*args, **kwargs):
        audio.unlink()
        yield None

    tag = Mock()
    monkeypatch.setattr(library_service, "mutate", disconnect_volume)
    monkeypatch.setattr(library_service, "library_tag_ids", lambda *args: {})
    monkeypatch.setattr(library_service, "apply_tag_delta", tag)
    with pytest.raises(StaleSnapshotError):
        library_service.apply_to_rekordbox(
            env.conn, "unused", "unused", env.cache, env.storage, [1]
        )
    tag.assert_not_called()
    assert repos.get_track(env.conn, 1)["status"] == "matched"


def test_relocated_explicit_selections_remain_verifiable_across_scopes(env):
    from syncbox import source_identity

    old, new = env.storage / "old.wav", env.storage / "retained.wav"
    old.write_bytes(b"audio")
    digest = hashlib.sha256(old.read_bytes()).hexdigest()
    repos.add_source(env.conn, "A" * 22)
    repos.replace_source_tracks(
        env.conn, 1, [dict(RADIO, spotify_track_id="x", status="missing")]
    )
    event = events_service.create_event(env.conn, env.storage, "Night")
    events_service.add_track(env.conn, event, title="Selected")
    for scope in ("event", "library"):
        missing_service.set_missing_status(
            env.conn, scope, 1, "relinked", path=old, sha256=digest
        )
    old.rename(new)
    source_identity.relocate_provenance(env.conn, old, new)
    for row in (
        repos.get_track(env.conn, 1),
        events_service.list_event_tracks(env.conn, 1)[0],
    ):
        assert row["selected_local_path"] == row["staging_file_path"] == str(new)
        assert source_identity.eligible_file(env.conn, row, new)


def test_a_label_does_not_undo_what_rekordbox_already_has(env):
    audio = env.storage / "a.wav"
    audio.write_bytes(b"audio")
    content = dict(EXTENDED, file_path=str(audio), resolved_path=str(audio))
    for status, valid in (("matched", False), ("imported", True)):
        assert source_identity.valid_link(env.conn, dict(RADIO, status=status), content, env.storage) is valid


def test_an_event_waits_for_the_drive_of_its_track(env):
    """Nothing is written, and the track is not declared missing."""
    event = events_service.create_event(env.conn, env.storage, "Night")
    events_service.add_track(env.conn, event, title=RADIO["title"])
    env.conn.execute("UPDATE event_tracks SET status = 'matched', content_id = 'x'")
    env.cache.rows = [rb_row("x", **RADIO, file_path="/Volumes/SYNCBOX TEST/a.wav",
                             resolved_path="/Volumes/SYNCBOX TEST/a.wav", file_missing=True)]
    events_service.match_event_tracks(env.conn, event, env.cache, env.storage)  # as the event opens
    with pytest.raises(library_service.ConflictError, match="drive_unplugged"):
        events_service.apply_event(env.conn, env.storage / "m.db", env.storage, env.cache, env.storage, event)
    (track,) = events_service.list_event_tracks(env.conn, event["id"])
    assert (track["status"], track["content_id"]) == ("matched", "x")


def test_a_file_that_will_not_open_is_not_a_lost_one(env):
    audio = env.storage / "a.wav"
    audio.write_bytes(b"audio")
    content = {"content_id": "x", "file_path": str(audio)}
    assert missing_service.away(content, env.storage) is None
    audio.chmod(0)
    assert missing_service.away(content, env.storage) == {"reason": "file_unreadable", "name": "a.wav"}
    audio.unlink()
    assert missing_service.away(content, env.storage) is None
