"""Offline collection integrity checks using temporary files and in-memory tables."""

from itertools import count
from unittest.mock import Mock

import pytest
from pyrekordbox.masterdb import models as tables
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session
from test_api import make_env, rb_row

from syncbox import api, dedup, rb_write


@pytest.mark.parametrize(
    "durations",
    [(1_000, 0, 179_000), (1_000, 3_000, 5_000), (1_000, None, 1_000)],
)
def test_duration_chains_cannot_authorize_duplicate_resolution(durations):
    rows = [
        rb_row(index, title="Mix", duration_ms=duration)
        for index, duration in enumerate(durations)
    ]
    group, = dedup.find_duplicate_groups(rows)
    assert group.warning


@pytest.mark.parametrize("delta", [1999, 2000, 2001])
def test_duration_boundary_applies_to_the_whole_group(delta):
    rows = [
        rb_row(index, title="Mix", duration_ms=100_000 + offset)
        for index, offset in enumerate((0, 1000, delta))
    ]
    group, = dedup.find_duplicate_groups(rows)
    assert group.warning is (delta > 2000)


def test_fuzzy_similarity_cannot_override_distinct_recording_codes():
    rows = [rb_row(n, title="Mix", isrc=f"FRABC260000{n}") for n in (1, 2)]
    group, = dedup.find_duplicate_groups(rows)
    assert group.warning


@pytest.mark.parametrize(
    "second",
    [
        {"title": "Mix (Extended Mix)"},
        {"artist": "Different performer"},
        {"duration_ms": 202_001},
        {"duration_ms": None},
    ],
)
def test_shared_recording_code_does_not_override_contradictory_evidence(second):
    first = rb_row("1", title="Mix (Radio Edit)", isrc="FRABC2600001")
    group, = dedup.find_duplicate_groups([first, {**first, "content_id": "2", **second}])
    assert group.warning


def test_duplicate_buckets_share_the_matchers_isrc_normalization():
    rows = [
        rb_row(n, title="Mix", isrc=code)
        for n, code in enumerate(("FRABC2600001", "fr-abc-26-00001"))
    ]
    group, = dedup.find_duplicate_groups(rows)
    assert not group.warning
    assert group.method == "isrc"


@pytest.mark.parametrize(
    "tracks",
    [
        ["A", "old", "B"],
        ["old", "keeper", "old", "B", "keeper"],
    ],
)
def test_replacement_preserves_every_playlist_position_and_repetition(tracks):
    engine = create_engine("sqlite+pysqlite:///:memory:")
    song = tables.DjmdSongPlaylist
    with Session(engine) as session:
        ids = count(100)
        session.generate_unused_id = lambda table: str(next(ids))

        @event.listens_for(session, "before_flush")
        def fake_update_sequence_numbers(sess, *args):
            for obj in sess.new:
                obj.usn = obj.rb_local_usn = 0

        for table in (tables.DjmdSongMyTag, song):
            table.__table__.create(engine)
        rb_write.tag_content(session, "old", "new-tag")
        for content_id in ("old", "keeper"):
            rb_write.tag_content(session, content_id, "shared-tag")
        for pos, track in enumerate(tracks, 1):
            session.add(
                song.create(
                    ID=str(pos), ContentID=track, PlaylistID="1", TrackNo=pos,
                    UUID=f"uuid{pos}", **rb_write.NEW_ROW_STATUS,
                )
            )
        session.flush()
        for _ in range(2):
            rb_write.reassign_memberships(session, "old", "keeper")
            active = session.query(song).filter_by(rb_local_deleted=0).order_by(song.TrackNo)
            assert [(s.ContentID, s.TrackNo) for s in active] == [
                ("keeper" if track == "old" else track, pos)
                for pos, track in enumerate(tracks, 1)
            ]
            tags = session.query(tables.DjmdSongMyTag).filter_by(rb_local_deleted=0)
            assert sorted((link.ContentID, link.MyTagID) for link in tags) == [
                ("keeper", "new-tag"), ("keeper", "shared-tag"),
            ]
    engine.dispose()


@pytest.mark.parametrize("spotify_id", ["example", None])
def test_untagged_writes_exclude_the_same_streaming_references_as_listing(
    tmp_path, monkeypatch, spotify_id
):
    stream = rb_row("7", spotify_track_id=spotify_id, file_path="spotify:track:example")
    env = make_env(tmp_path, [stream])
    write = Mock(side_effect=AssertionError("unexpected Rekordbox mutation"))
    monkeypatch.setattr(api, "mutate", write)
    try:
        assert env.client.get("/api/untagged").json()["tracks"] == []
        result = env.client.post("/api/untagged/delete", json={"content_ids": ["7"]})
        assert result.status_code == 200
        assert result.json() == {
            "soft_deleted": [],
            "skipped": [{"content_id": "7", "reason": "streaming"}],
        }
        tag = env.client.post("/api/untagged/tag", json={
            "tags": {"7": ["Rock"]}, "fingerprint": env.cache.current_fingerprint})
        assert tag.status_code == 409
        write.assert_not_called()
    finally:
        env.client.close()
        env.conn.close()
