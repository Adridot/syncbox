"""Library sync orchestration: Spotify playlist sources -> app DB ->
Rekordbox import (SPEC-UNIFIED 5.6, statuses per section 4).

sync_one_source() drives the pure sync diff/reconcile/match pipeline with real
I/O around it: paginated playlist fetch through the 5.9-retrying SpotifyClient
(spared when the snapshot_id did not change; a run is recorded either way), and
persistence through repos. The rows are compared with Rekordbox on every run,
since it changes independently from Spotify.

apply_to_rekordbox() is the ONLY bridge from library rows into master.db:
- rows must be 'matched'/'ready' (5.6) - anything else is a ConflictError
  (the HTTP layer maps it to 409);
- a track is tagged with ITS OWN tags: they start as source.tags and carry
  the user's edits since;
- the library MyTags must PRE-EXIST in master.db (5.6):
  Syncbox never auto-creates library tags - a missing one is a
  ConflictError naming it;
- all tagging happens inside ONE safety.mutate() unit-of-work, as D16 add
  deltas (apply_tag_delta - never a union overwrite); app-DB rows flip to
  'imported' only AFTER the master.db commit is durable (re-applying after
  a mid-flight failure is safe: tag_content is idempotent).
"""

from contextlib import nullcontext
from datetime import datetime

from syncbox import link_recovery, missing_service, repos, source_identity
from syncbox.rb import open_readonly
from syncbox.rb_write import (
    apply_tag_delta,
    import_recording,
    open_rekordbox,
)
from syncbox.safety.mutate import BackupRotation, mutate
from syncbox.spotify import cover_of
from syncbox.staging import reclassify_stale_ready, staged_file_ok
from syncbox.sync import sync_source

# 'imported' too: a tag added since then has to reach Rekordbox as well
IMPORTABLE_STATUSES = frozenset({"matched", "ready", "imported"})


class ConflictError(RuntimeError):
    """Precondition failed (wrong row status, missing MyTag) - HTTP 409."""


class MissingTagsError(ConflictError):
    """Tags that no longer exist in Rekordbox; ``tags`` names them."""

    def __init__(self, tags):
        self.tags = ", ".join(sorted(tags))
        super().__init__(f"these MyTags are not in Rekordbox: {self.tags}")


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _spotify_track(item: dict) -> dict | None:
    """Map one playlist item to the matcher's track shape; None for
    unplayable items (removed tracks, episodes, local files without id)."""
    item = item or {}
    track = item.get("item") or item.get("track") or {}
    if not track.get("id") or track.get("type") not in (None, "track"):
        return None
    return {
        "spotify_track_id": track["id"],
        "title": track.get("name"),
        "artist": ", ".join(
            a.get("name") for a in track.get("artists", ()) if a.get("name")
        ),
        "duration_ms": track.get("duration_ms"),
        # D20: only the isrc field - NEVER the barcode tag as an ISRC stand-in.
        "isrc": (track.get("external_ids") or {}).get("isrc"),
        "cover_url": cover_of(track.get("album")),
    }


def _collect_tracks(spotify_client, first_payload: dict) -> list[dict]:
    """Flatten modern ``items/item`` or legacy ``tracks/track`` pages."""
    tracks: list[dict] = []
    page = first_payload.get("items")
    if not isinstance(page, dict):
        page = first_payload.get("tracks")
    if not isinstance(page, dict):
        raise ConflictError("spotify_playlist_unreadable")
    expected = page.get("total")
    received = 0
    visited = set()
    while True:
        items = page.get("items")
        if not isinstance(items, list):
            raise ConflictError("Spotify returned an invalid playlist items page")
        # Compare raw counts before filtering episodes and unavailable tracks.
        # A partial page must never look like the user removed the rest.
        if page.get("offset", received) != received:
            raise ConflictError("Spotify returned inconsistent playlist pages")
        received += len(items)
        for item in items:
            mapped = _spotify_track(item)
            if mapped is not None:
                tracks.append(mapped)
        next_url = page.get("next")
        if not next_url:
            if expected is not None and received != expected:
                raise ConflictError("spotify_playlist_unreadable")
            return tracks
        if not isinstance(next_url, str) or next_url in visited:
            raise ConflictError("spotify_playlist_unreadable")
        visited.add(next_url)
        page = spotify_client.get(next_url)


def fetch_playlist(spotify_client, playlist_id: str) -> list[dict]:
    """Every playable track of a playlist. Network only: call it unlocked."""
    return _collect_tracks(spotify_client, spotify_client.get(f"/playlists/{playlist_id}"))


def _to_db_row(row: dict) -> dict:
    """One sync.sync_source output row -> library_tracks column dict.

    Rows carrying fresh Spotify metadata refresh title/artist/duration/isrc/cover;
    removed_from_source rows (no 'spotify' key) keep their stored fields.
    """
    spotify = row.get("spotify")
    out = {
        "spotify_track_id": row["spotify_track_id"],
        "status": row["status"],
        "content_id": row.get("content_id"),
        "match_method": row.get("match_method"),
        "confidence": row.get("confidence"),
        "staging_file_path": row.get("staging_file_path"),
        "tags": row.get("tags") or [],
        "prior_status": row.get("prior_status"),
    }
    fields = spotify if spotify is not None else row
    for column in ("title", "artist", "duration_ms", "isrc", "cover_url"):
        out[column] = fields.get(column)
    return out


def _sync_stats(rows: list[dict]) -> dict:
    stats = {"total": len(rows)}
    for row in rows:
        stats[row["status"]] = stats.get(row["status"], 0) + 1
    return stats


def sync_one_source(conn, spotify_client, cache, storage_root, source, *, lock=None):
    """Sync one followed playlist; returns {skipped, snapshot_id, stats}.

    All the Spotify requests happen first; ``lock`` is entered once, after
    them, for the app-DB part. Spotify's snapshot_id spares the pagination of
    a playlist that did not change; a sync_run row is recorded either way (5.6
    history contract).
    """
    started = _now()
    payload = spotify_client.get(f"/playlists/{source['spotify_playlist_id']}")
    snapshot_id = payload.get("snapshot_id")
    unchanged = bool(snapshot_id) and snapshot_id == source.get("snapshot_id")
    spotify_tracks = None if unchanged else _collect_tracks(spotify_client, payload)
    with lock or nullcontext(), repos.transaction(conn):
        current = repos.get_source(conn, source["id"])
        if current is None:
            raise KeyError("this playlist is no longer followed")
        if any(
            current[key] != source.get(key)
            for key in ("spotify_playlist_id", "snapshot_id", "enabled")
        ):
            raise ConflictError("the playlist changed while syncing; run it again")
        return _store_sync(
            conn, cache, storage_root, current, payload, spotify_tracks, started
        )


def _store_sync(conn, cache, storage_root, source, payload, spotify_tracks, started):
    """``spotify_tracks`` is None for an unchanged playlist: its stored tracks
    then go through the same pass, because Rekordbox changes on its own - a
    linked track can be gone, a missing one can be there by now."""
    snapshot_id = payload.get("snapshot_id")
    previous = repos.list_source_tracks(conn, source["id"])
    # staged-file-integrity: a prior 'ready' whose staged file vanished must
    # come back actionable, so the diff sees the corrected state.
    stale = reclassify_stale_ready(conn, "library_tracks", previous)
    stored = {row["spotify_track_id"]: _to_db_row(row) for row in previous}
    for row in previous:  # one that left can come back, not without its file
        if row["status"] == "removed_from_source" and not staged_file_ok(row["staging_file_path"]):
            row["staging_file_path"] = None
    unchanged = spotify_tracks is None
    if unchanged:
        spotify_tracks = [t for t in previous if t["status"] != "removed_from_source"]

    collection = cache.get(storage_root)
    rows = sync_source(
        previous, spotify_tracks, collection, source["tags"],
        {row["content_id"] for row in collection if missing_service.unreachable(row, storage_root)},
    )
    # One DB row per (source, spotify_track_id) - section 4. diff_tracks
    # emits a trailing 'ignored' marker for a duplicate playlist OCCURRENCE
    # (5.6: the occurrence is ignored, never the track itself), so the FIRST
    # row - the track's real state - wins at persistence.
    db_rows: dict[str, dict] = {}
    for row in rows:
        db_rows.setdefault(row["spotify_track_id"], _to_db_row(row))
    changed = [row for key, row in db_rows.items() if row != stored.get(key)]
    if changed:
        repos.replace_source_tracks(conn, source["id"], changed)
    images = payload.get("images") or []
    repos.update_source(
        conn,
        source["id"],
        name=payload.get("name") or source["name"],
        snapshot_id=snapshot_id,
        status="synced",
        cover_url=(images[0].get("url") if images else None) or source.get("cover_url"),
    )
    skipped = unchanged and not changed and not stale
    stats = {"skipped": True} if skipped else _sync_stats(rows)
    repos.record_sync_run(conn, source["id"], started, _now(), snapshot_id, stats)
    return {"skipped": skipped, "snapshot_id": snapshot_id, "stats": stats}


def library_tag_ids(db_path, tag_names) -> dict[str, str]:
    """{name: ACTIVE MyTag id} for every name; a missing one -> ConflictError.

    5.6: the library MyTags must pre-exist - Syncbox creates MyTags for
    events only, never silently for library sources. Read-only lookup;
    categories (ParentID='root') are not tags and never match.
    """
    if not tag_names:
        return {}
    conn = open_readonly(db_path)
    try:
        found: dict[str, str] = {}
        for tag_id, name in conn.execute(
            "SELECT ID, Name FROM djmdMyTag "
            "WHERE rb_local_deleted = 0 AND ParentID != 'root'"
        ):
            found.setdefault(name, str(tag_id))
    finally:
        conn.close()
    missing = [name for name in tag_names if name not in found]
    if missing:
        raise MissingTagsError(missing)
    return {name: found[name] for name in tag_names}


def apply_to_rekordbox(
    conn,
    db_path,
    backups_root,
    cache,
    storage_root,
    track_ids: list[int],
    *,
    reviewed_identities=None,
    retention: int = 20,
    app_db_path=None,
) -> dict:
    """Import selected library rows, whatever their source: tag their
    Rekordbox content inside ONE mutate() - one backup for the whole
    selection - then mark them 'imported'."""
    tracks = []
    for track_id in track_ids:
        track = repos.get_track(conn, track_id)
        if track is None:
            raise KeyError(f"library track {track_id} not found")
        tracks.append(track)

    wrong_status = [t for t in tracks if t["status"] not in IMPORTABLE_STATUSES]
    if wrong_status:
        raise ConflictError(
            "only matched, ready or imported rows can be applied (5.6); refused: "
            + ", ".join(f"{t['id']}={t['status']}" for t in wrong_status)
        )
    collection = list(cache.get(storage_root))
    current = {str(row["content_id"]): row for row in collection}
    for track in tracks:
        source_identity.check_review(track, current, reviewed_identities, allow_missing=True)

    # staged-file-integrity: verify staged files BEFORE mutate() so no
    # Rekordbox write is attempted for a vanished file. Invalid rows are
    # reclassified 'missing' + excluded; the valid rows import normally.
    reclassified = [t["id"] for t in reclassify_stale_ready(conn, "library_tracks", tracks)]
    tracks = [t for t in tracks if t["status"] in IMPORTABLE_STATUSES]
    unlinked = [t for t in tracks if not t["content_id"] and t["status"] != "ready"]
    if unlinked:
        raise ConflictError(
            "rows without a Rekordbox link or staged file cannot be imported: "
            + ", ".join(str(t["id"]) for t in unlinked)
        )
    if not tracks:
        return {"imported": 0, "reclassified_missing": reclassified}

    with repos.transaction(conn):
        for track in tracks:
            if track["status"] == "ready":
                continue
            content = current.get(str(track["content_id"]))
            if not source_identity.valid_link(conn, track, content, storage_root):
                reclassified.append(track["id"])
                if missing_service.away(content, storage_root):
                    track["status"] = "away"  # left out of this write, still linked
                    continue
                conn.execute(
                    "UPDATE library_tracks SET status = 'missing', content_id = NULL, "
                    "confidence = NULL, updated_at = datetime('now') WHERE id = ?",
                    (track["id"],),
                )
                track["status"] = "missing"
    tracks = [t for t in tracks if t["status"] in IMPORTABLE_STATUSES]
    if not tracks:
        return {"imported": 0, "reclassified_missing": reclassified}
    tag_ids = library_tag_ids(db_path, {name for t in tracks for name in t["tags"]})
    imported: list[tuple[int, str]] = []
    rotation = BackupRotation()
    memberships: list[tuple[str, str]] = []
    change = link_recovery.LinkWrite(
        conn, storage_root, kind="library", links=imported, memberships=memberships
    )
    with change, mutate(
        db_path,
        backups_root,
        retention=retention,
        expected_fingerprint=cache.current_fingerprint,
        open_db=open_rekordbox,
        invalidate_cache=cache.invalidate,
        app_db_path=app_db_path,
        rotation=rotation,
        link_write=change,
        backup_reason="library_apply",
    ) as db:
        for track in tracks:
            source_identity.require_current_audio(conn, track, current, storage_root, reviewed_identities)
            content_id = track["content_id"]
            if track["status"] == "ready":
                content_id = import_recording(db, track, collection, storage_root)
            # D16: tag edits are add/remove deltas, never a union overwrite.
            assigned = [tag_ids[name] for name in track["tags"]]
            apply_tag_delta(db, content_id, add_tag_ids=assigned)
            memberships.extend((str(content_id), str(tag)) for tag in assigned)
            imported.append((track["id"], str(content_id)))

    rotation.finish()
    return {"imported": len(tracks), "reclassified_missing": reclassified}
