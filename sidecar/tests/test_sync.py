"""Tests for library sync diffing (SPEC-UNIFIED 5.6)."""

from syncbox.sync import diff_tracks, reconcile_links, sync_source

TAGS = ["House", "2026"]


def sp(track_id, title="Strobe", artist="deadmau5", duration_ms=200_000, isrc=None):
    return {
        "spotify_track_id": track_id,
        "title": title,
        "artist": artist,
        "duration_ms": duration_ms,
        "isrc": isrc,
    }


def prior(track_id, status, **kw):
    row = {"spotify_track_id": track_id, "status": status, "tags": ["Old"]}
    row.update(kw)
    return row


def by_id(rows):
    keyed = {}
    for row in rows:
        keyed.setdefault(row["spotify_track_id"], []).append(row)
    return keyed


def test_fresh_track_is_new_and_inherits_source_tags():
    rows = diff_tracks([], [sp("t1")], TAGS)
    assert rows[0]["status"] == "new"
    assert rows[0]["tags"] == TAGS
    assert rows[0]["tags"] is not TAGS  # copy, not shared reference


def test_playlist_internal_duplicate_is_ignored():
    rows = diff_tracks([], [sp("t1"), sp("t1")], TAGS)
    assert [r["status"] for r in rows] == ["new", "ignored"]


def test_ignored_and_ready_carried_as_is():
    previous = [prior("t1", "ignored"), prior("t2", "ready", content_id="c9")]
    rows = diff_tracks(previous, [sp("t1"), sp("t2")], TAGS)
    keyed = by_id(rows)
    assert keyed["t1"][0]["status"] == "ignored"
    assert keyed["t2"][0]["status"] == "ready"
    assert keyed["t2"][0]["content_id"] == "c9"
    assert keyed["t1"][0]["tags"] == ["Old"]  # carried rows keep their tags


def test_imported_and_matched_reconciled_not_rematched():
    previous = [
        prior("t1", "imported", content_id="c1"),
        prior("t2", "matched", content_id="c2", confidence=91),
    ]
    rows = diff_tracks(previous, [sp("t1"), sp("t2")], TAGS)
    keyed = by_id(rows)
    assert keyed["t1"][0]["status"] == "imported"
    assert keyed["t1"][0]["content_id"] == "c1"
    assert keyed["t2"][0]["status"] == "matched"
    assert keyed["t2"][0]["confidence"] == 91


def test_reconciliation_preserves_valid_automatic_and_manual_links_exactly():
    automatic = prior(
        "t1", "matched", content_id="c1", match_method="isrc", confidence=100
    )
    manual = prior(
        "t2", "imported", content_id="c2", match_method="manual", confidence=73
    )
    candidates = [
        {"content_id": "c1"},
        {"content_id": "c2"},
    ]

    rows = reconcile_links([automatic, manual], candidates)

    assert rows == [automatic, manual]
    assert rows[0] is automatic
    assert rows[1] is manual


def test_reconciliation_rematches_stale_link_with_fresh_spotify_metadata():
    stale = prior(
        "t1",
        "imported",
        content_id="gone",
        title="Stored title",
        artist="Stored artist",
        isrc="OLD",
        spotify=sp("t1", title="Fresh title", artist="Fresh artist", isrc="NEW"),
    )
    replacement = {
        "content_id": "replacement",
        "title": "Fresh title",
        "artist": "Fresh artist",
        "duration_ms": 200_000,
        "isrc": "NEW",
    }

    rows = reconcile_links([stale], [replacement])

    assert rows[0]["status"] == "matched"
    assert rows[0]["content_id"] == "replacement"
    assert rows[0]["match_method"] == "isrc"
    assert rows[0]["confidence"] == 100


def test_reconciliation_maps_ambiguous_stale_link_to_conflict():
    stale = prior(
        "t1",
        "matched",
        content_id="gone",
        title="Strobe",
        artist="deadmau5",
        duration_ms=200_000,
        isrc=None,
    )
    twins = [
        {
            "content_id": "c1",
            "title": "Strobe",
            "artist": "deadmau5",
            "duration_ms": 200_000,
            "isrc": None,
        },
        {
            "content_id": "c2",
            "title": "Strobe",
            "artist": "deadmau5",
            "duration_ms": 200_050,
            "isrc": None,
        },
    ]

    rows = reconcile_links([stale], twins)

    assert rows[0]["status"] == "conflict"
    assert rows[0]["content_id"] == "c1"
    assert rows[0]["match_method"] == "fuzzy"


def test_reconciliation_treats_streaming_only_target_as_stale_and_missing():
    stale = prior(
        "t1",
        "matched",
        content_id="stream",
        title="Strobe",
        artist="deadmau5",
        duration_ms=200_000,
        isrc="X1",
    )
    streaming_reference = {
        "content_id": "stream",
        "title": "Strobe",
        "artist": "deadmau5",
        "duration_ms": 200_000,
        "isrc": "X1",
        "spotify_track_id": "spotify-reference",
    }

    rows = reconcile_links([stale], [streaming_reference])

    assert rows[0]["status"] == "missing"
    assert rows[0]["content_id"] is None
    assert rows[0]["match_method"] is None
    assert rows[0]["confidence"] == 0


def test_reconciliation_leaves_unrelated_lifecycle_states_unchanged():
    rows = [
        prior("t1", "ready", content_id="gone"),
        prior("t2", "ignored", content_id="gone"),
        prior("t3", "removed_from_source", content_id="gone"),
    ]

    reconciled = reconcile_links(rows, [])

    assert reconciled == rows
    assert all(after is before for after, before in zip(reconciled, rows))


def test_full_sync_reconciles_carried_link_and_matches_fresh_row():
    previous = [prior("t1", "matched", content_id="gone")]
    spotify_tracks = [
        sp("t1", title="Replacement", isrc="REPLACED"),
        sp("t2", title="Fresh", isrc="FRESH"),
    ]
    candidates = [
        {
            "content_id": "c1",
            "title": "Replacement",
            "artist": "deadmau5",
            "duration_ms": 200_000,
            "isrc": "REPLACED",
        },
        {
            "content_id": "c2",
            "title": "Fresh",
            "artist": "deadmau5",
            "duration_ms": 200_000,
            "isrc": "FRESH",
        },
    ]

    rows = sync_source(previous, spotify_tracks, candidates, TAGS)

    keyed = by_id(rows)
    assert keyed["t1"][0]["content_id"] == "c1"
    assert keyed["t1"][0]["status"] == "matched"
    assert keyed["t2"][0]["content_id"] == "c2"
    assert keyed["t2"][0]["status"] == "matched"


def test_conflict_missing_and_new_are_rematched():
    previous = [
        prior("t1", "conflict"),
        prior("t2", "missing"),
        prior("t3", "new"),
    ]
    rows = diff_tracks(previous, [sp("t1"), sp("t2"), sp("t3")], TAGS)
    assert all(r["status"] == "new" for r in rows)
    # prior tags survive the re-match reset
    assert all(r["tags"] == ["Old"] for r in rows)


def test_absent_from_playlist_becomes_removed_from_source():
    previous = [prior("t1", "imported", content_id="c1"), prior("t2", "missing")]
    rows = diff_tracks(previous, [], TAGS)
    assert {r["spotify_track_id"]: r["status"] for r in rows} == {
        "t1": "removed_from_source",
        "t2": "removed_from_source",
    }
    keyed = by_id(rows)
    assert keyed["t1"][0]["content_id"] == "c1"  # RB linkage kept (5.6)


def test_full_sync_matches_fresh_rows():
    candidates = [
        {
            "content_id": "c1",
            "title": "Strobe",
            "artist": "deadmau5",
            "duration_ms": 200_000,
            "isrc": "X1",
        }
    ]
    rows = sync_source([], [sp("t1", isrc="X1"), sp("t2", title="Nothing Like It")],
                       candidates, TAGS)
    keyed = by_id(rows)
    assert keyed["t1"][0]["status"] == "matched"
    assert keyed["t1"][0]["match_method"] == "isrc"
    assert keyed["t1"][0]["confidence"] == 100
    assert keyed["t2"][0]["status"] == "missing"
    assert keyed["t2"][0]["content_id"] is None


def test_a_version_refused_by_hand_stays_refused():
    """« None of these » used to last until the next sync."""
    twin = {"content_id": "c1", "title": "Strobe", "artist": "deadmau5",
            "duration_ms": 200_000, "isrc": "X1"}
    refused = prior("t1", "missing", match_method="manual")
    unseen = prior("t2", "missing")
    rows = sync_source([refused, unseen], [sp("t1", isrc="X1"), sp("t2", isrc="X1")], [twin], TAGS)
    assert [(r["status"], r.get("content_id")) for r in rows] == [
        ("missing", None),
        ("matched", "c1"),
    ]


def test_a_track_put_back_in_its_playlist_keeps_the_answer_given_by_hand():
    gone = [
        prior("t1", "removed_from_source", match_method="manual", content_id="c1"),
        prior("t2", "removed_from_source", match_method="manual", content_id=None),
        prior("t3", "removed_from_source", match_method="isrc", content_id="c3"),
    ]
    rows = diff_tracks(gone, [sp("t1"), sp("t2"), sp("t3")], TAGS)
    assert [r["status"] for r in rows] == ["matched", "missing", "new"]


def test_ambiguous_fresh_match_is_conflict_in_library_vocabulary():
    twins = [
        {"content_id": "c1", "title": "Strobe", "artist": "deadmau5",
         "duration_ms": 200_000, "isrc": None},
        {"content_id": "c2", "title": "Strobe", "artist": "deadmau5",
         "duration_ms": 200_050, "isrc": None},
    ]
    rows = sync_source([], [sp("t1")], twins, TAGS)
    assert rows[0]["status"] == "conflict"
    assert rows[0]["content_id"] == "c1"  # best is still linked


def test_a_track_that_left_and_is_back_finds_its_answer_again():
    gone = [
        prior("t1", "removed_from_source", prior_status="missing"),
        prior("t2", "removed_from_source", staging_file_path="/Music/mine.wav"),
        prior("t3", "removed_from_source", match_method="manual", staging_file_path="/Music/mine.wav"),
        prior("t4", "removed_from_source", staging_file_path=None),
    ]
    rows = diff_tracks(gone, [sp(row["spotify_track_id"]) for row in gone], TAGS)
    assert [row["status"] for row in rows] == ["ignored", "ready", "ready", "new"]
    assert rows[1]["staging_file_path"] == "/Music/mine.wav"
