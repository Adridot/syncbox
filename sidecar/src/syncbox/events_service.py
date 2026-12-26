"""Events service: temporary imports around one gig (SPEC-UNIFIED 5.7 +
11.1/11.2, SPEC-01 1.8).

Legal scope (SPEC-UNIFIED 6.5/11.1): event tracks come from Spotify
METADATA (an injected resolver over the read-only Spotify API), manual
title/artist entry, audio files the user already lawfully owns, or the
separately enabled optional acquisition component. This module contains
no provider credentials or download implementation.

Write-path discipline: every master.db write below goes through
safety.mutate() + rb_write helpers (3.1: no escape hatch); previews and
matching read through rb.SnapshotCache / rb.open_readonly only.
"""

import os
import re
import sqlite3
import unicodedata
from datetime import UTC, date, datetime
from pathlib import Path

from syncbox import event_delete, link_recovery, missing_service, relink, source_identity
from syncbox.event_delete import _file_id, _same_name
from syncbox.library_service import ConflictError
from syncbox.matching import _isrc, find_recording, local_candidate, match
from syncbox.platform_os import delete_file
from syncbox.provider_http import artwork_url
from syncbox.rb_write import (
    audio_metadata,
    create_or_repair_smart_playlist,
    ensure_playlist_folder,
    find_or_create_mytag,
    import_recording,
    open_rekordbox,
    tag_content,
)
from syncbox.safety.mutate import BackupRotation, StaleSnapshotError, mutate
from syncbox.safety.paths import SYNC_DIR_NAME, resolve_stored_path
from syncbox.staging import reclassify_stale_ready, staged_file_ok

EVENT_FOLDER_NAME = "Event Imports"
SITUATION_CATEGORY = "Situation"
XML_NAME = "masterPlaylists6.xml"
# event-playlist-refresh: 'removed_upstream' (a playlist-sourced track that
# left the playlist) is a SIGNAL, never work. It is deliberately absent from
# all three sets below, from apply_event's applicable set and from both
# events_list aggregates: a departure alone must not flip a fully applied
# event back to partially_applied, must not be counted by the +n badge, and
# must not be re-matched nor claim a staged file while it awaits a decision.
# The row's previous status is parked in prior_status; 'keep' puts it back.
# SPEC-UNIFIED 11.2: applied when none of these remain, else partially_applied.
PENDING_STATUSES = frozenset(
    {"matched", "ready", "missing", "ambiguous", "acquisition_failed"}
)
APPLIED_EVENT_STATUSES = frozenset({"applied", "partially_applied"})
# Statuses re-run through the matcher; ready/applied/ignored are never
# re-matched (a staged or already-applied track must not flip back).
REMATCHED_STATUSES = frozenset(
    {"missing", "ambiguous", "matched", "acquisition_failed"}
)
CLAIMABLE_STATUSES = frozenset({"missing", "acquisition_failed"})

_SLUG_JUNK = re.compile(r"[^a-z0-9]+")


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def slugify(name: str) -> str:
    """ASCII slug: NFKD-folded, lowercase, non-alphanumerics collapsed to '-'."""
    text = unicodedata.normalize("NFKD", name or "").encode("ascii", "ignore").decode()
    text = _SLUG_JUNK.sub("-", text.lower()).strip("-")
    return text or "event"


def get_event(conn, event_id) -> dict | None:
    row = conn.execute("SELECT * FROM events WHERE id = ?", (event_id,)).fetchone()
    return dict(row) if row is not None else None


def list_events(conn) -> list[dict]:
    return [dict(row) for row in conn.execute("SELECT * FROM events ORDER BY id")]


def list_event_tracks(conn, event_id) -> list[dict]:
    return [
        dict(row)
        for row in conn.execute(
            "SELECT * FROM event_tracks WHERE event_id = ? ORDER BY id", (event_id,)
        )
    ]


# --- creation (5.7: 3 modes - from playlist / empty / link or manual entry) ------


class EventNameTaken(ValueError):
    """Another event already answers to this name in Rekordbox."""


def event_day(value) -> str | None:
    """'YYYY-MM-DD', or None for an event without a day."""
    if value is None or value == "":
        return None
    if not isinstance(value, str) or date.fromisoformat(value).isoformat() != value:
        raise ValueError("held_on must be a calendar date in YYYY-MM-DD format")
    return value


def check_event_name(conn, name, event_id=None):
    """Reserve both Rekordbox identities before claiming a staging directory."""
    if not isinstance(name, str) or not name.strip():
        raise ValueError("event name is required")
    name = name.strip()
    key = unicodedata.normalize("NFC", name).casefold()
    for row in conn.execute("SELECT id, name, default_tag FROM events"):
        if row["id"] != event_id and any(
            unicodedata.normalize("NFC", (value or "").strip()).casefold() == key
            for value in (row["name"], row["default_tag"])
        ):
            raise EventNameTaken("event name or MyTag already in use")
    return name


def create_event(
    conn, storage_root, name, *, spotify_playlist_id=None, manual=False, held_on=None
):
    """Create an event with its staging dir claimed ATOMICALLY.

    Modes (5.7/11.1): from a followed playlist or a Spotify link (the API
    layer resolves the link to ``spotify_playlist_id``), or empty/manual
    metadata entry (no playlist -> identity 'manual:<slug>'). The staging
    dir <storage_root>/<SYNC_DIR_NAME>/events/<slug> is claimed with
    mkdir(exist_ok=False); slug collision walks '-2', '-3', ...
    """
    if manual and spotify_playlist_id:
        raise ValueError("a manual event cannot also carry a spotify_playlist_id")
    name = check_event_name(conn, name)
    held_on = event_day(held_on)
    events_root = (
        Path(os.path.expanduser(os.fspath(storage_root))) / SYNC_DIR_NAME / "events"
    )
    events_root.mkdir(parents=True, exist_ok=True)
    base = slugify(name)
    suffix = 1
    while True:
        slug = base if suffix == 1 else f"{base}-{suffix}"
        suffix += 1
        staging = events_root / slug
        try:
            staging.mkdir(exist_ok=False)  # the atomic slug claim (5.7)
        except FileExistsError:
            continue
        audio_dir = staging / "audio"
        try:
            audio_dir.mkdir()
            cur = conn.execute(
                "INSERT INTO events (name, slug, default_tag,"
                " spotify_playlist_id, staging_dir, held_on, status)"
                " VALUES (?, ?, ?, ?, ?, ?, 'pending')",
                (
                    name,
                    slug,
                    name,  # default_tag = event name, category 'Situation' (4/5.7)
                    spotify_playlist_id or f"manual:{slug}",
                    str(staging),
                    held_on,
                ),
            )
        except sqlite3.IntegrityError:
            # A DB row holds this slug but its dir was gone (user deleted it
            # by hand): release the freshly claimed dir and walk on.
            audio_dir.rmdir()
            staging.rmdir()
            continue
        except BaseException:
            if audio_dir.is_dir():
                audio_dir.rmdir()
            staging.rmdir()
            raise
        return get_event(conn, cur.lastrowid)


# --- track additions (11.1/11.2) ---------------------------------------------------


def add_track(
    conn,
    event,
    *,
    spotify_track_id=None,
    resolver=None,
    title=None,
    artist=None,
    origin="manual",
    resolved_source=None,
) -> dict:
    """Add a track: Spotify metadata via the injected ``resolver`` callable
    (the API layer wires SpotifyClient - 11.1), or manual {title, artist}.

    On an applied/partially_applied event the row is flagged
    ``added_after_apply`` (the 11.2 delta) - additions are NEVER blocked.

    ``origin`` (0010, event-playlist-refresh) records provenance:
    'playlist' for a row imported from the event's playlist (creation OR
    refresh), 'manual' for anything the user asked for by hand or by link.
    """
    event = get_event(conn, event["id"])
    if event is None or event.get("delete_phase"):
        raise ValueError("event is unavailable")
    source = resolved_source or {}
    if resolved_source is not None:
        if source.get("provider") not in {"spotify", "deezer", "youtube", "soundcloud"} or not source.get("item_id"):
            raise ValueError("invalid resolved source identity")
        meta = source
        spotify_track_id = source["item_id"] if source["provider"] == "spotify" else None
    elif spotify_track_id is not None:
        if resolver is None:
            raise ValueError("spotify_track_id requires a resolver callable")
        meta = resolver(spotify_track_id) or {}
        source = {"provider": "spotify", "item_id": spotify_track_id,
                  "url": f"https://open.spotify.com/track/{spotify_track_id}"}
    else:
        if not title:
            raise ValueError("manual entry requires at least a title")
        meta = {"title": title, "artist": artist}
    delta = 1 if event["status"] in APPLIED_EVENT_STATUSES else 0
    cur = conn.execute(
        "INSERT INTO event_tracks (event_id, spotify_track_id, title, artist,"
        " duration_ms, isrc, status, added_after_apply, origin, updated_at,"
        " source_provider, source_item_id, source_url, source_import_id, source_position,"
        " cover_url)"
        " VALUES (?, ?, ?, ?, ?, ?, 'missing', ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            event["id"],
            spotify_track_id,
            meta.get("title"),
            meta.get("artist"),
            meta.get("duration_ms"),
            meta.get("isrc"),
            delta,
            origin,
            _now(),
            source.get("provider"),
            source.get("item_id"),
            source.get("url"),
            source.get("import_id"),
            source.get("position"),
            artwork_url(meta.get("cover_url")),
        ),
    )
    row = conn.execute(
        "SELECT * FROM event_tracks WHERE id = ?", (cur.lastrowid,)
    ).fetchone()
    return dict(row)


# --- playlist refresh (event-playlist-refresh) -------------------------------------

_REFRESHED_COLUMNS = ("title", "artist", "duration_ms", "isrc")
# A row the user already took a decision on is not re-signalled: 'ignored' is
# a rejection that must stick (and its prior_status belongs to D22 unignore),
# 'removed_upstream' is already signalled, and 'removed' (event-track-removal)
# is a track that has LEFT the event - a departure signal on it would be
# meaningless and would give it back a prior_status the 'keep' action would
# then restore.
_UNSIGNALLABLE = frozenset({"ignored", "removed_upstream", "removed"})


def refresh_from_playlist(conn, event, fetched: list[dict]) -> dict:
    """Reconcile the event with ``fetched`` (library_service.fetch_playlist)
    IN PLACE; returns {added, updated, removed}, plus the row behind each count
    in ``changes`` (kind: added, updated, returned or removed; ``was``: what the
    row was called before) and, in ``set_aside``, how many playlist tracks stay
    out because the user refused them or took them out.

    NOT the 5.6 library diff: sync_one_source replaces a source's rows
    wholesale because a library row carries no irreplaceable local state,
    while an event row carries content_id, staging_file_path, the 11.2
    added_after_apply flag and its acquisition history. So this is a
    three-bucket reconciliation keyed on spotify_track_id over the
    origin='playlist' rows only - a link-added, hand-typed or adopted row is
    never compared to the playlist and never touched.

    Taking the playlist already fetched means a Spotify failure leaves every
    event track exactly as it was. No master.db write anywhere here, so it
    runs with Rekordbox open.

    'updated' counts the rows whose metadata ACTUALLY moved, never every
    survivor: added + updated + removed == 0 is what tells the user the
    playlist has not changed (spec scenario), and a 27-track playlist
    reporting 27 updates every time would make that unreachable.
    """
    event = get_event(conn, event["id"])
    # An event is a SET of tracks, not a running order: collapse duplicate
    # playlist occurrences on spotify_track_id, first wins (as sync does).
    playlist: dict[str, dict] = {}
    for meta in fetched:
        playlist.setdefault(meta["spotify_track_id"], meta)

    tracks = list_event_tracks(conn, event["id"])
    carried = {t["spotify_track_id"] for t in tracks if t["spotify_track_id"]}
    now = _now()
    updated = removed = 0
    changes = []

    def note(track, kind, was=None):
        changes.append({"track_id": track["id"], "kind": kind, "was": was})

    for track in tracks:
        if track["origin"] != "playlist":
            continue
        meta = playlist.get(track["spotify_track_id"])
        if meta is None:
            if track["status"] in _UNSIGNALLABLE:
                continue
            # Signal only: prior_status is what 'keep' restores, and nothing
            # here writes to Rekordbox or touches the staged file.
            conn.execute(
                "UPDATE event_tracks SET status = 'removed_upstream',"
                " prior_status = ?, updated_at = ? WHERE id = ?",
                (track["status"], now, track["id"]),
            )
            removed += 1
            note(track, "removed")
            continue
        if track["status"] == "removed_upstream":
            # It CAME BACK. Clearing the signal here is the one case where the
            # survivor bucket may move a status: leaving it signalled would
            # report a departure the playlist just contradicted, and the only
            # way out would be 'keep', which flips origin to 'manual' and
            # drops the row from playlist tracking for good.
            conn.execute(
                "UPDATE event_tracks SET status = ?, prior_status = NULL,"
                " updated_at = ? WHERE id = ?",
                (track["prior_status"] or "missing", now, track["id"]),
            )
            track = dict(track, status=track["prior_status"] or "missing")
            came_back = True
        else:
            came_back = False
        cover = artwork_url(meta.get("cover_url"))
        if cover and cover != track["cover_url"]:
            # never counted: the user is told of the music, not of its picture
            conn.execute(
                "UPDATE event_tracks SET cover_url = ? WHERE id = ?", (cover, track["id"])
            )
        changed = {c: meta.get(c) for c in _REFRESHED_COLUMNS if meta.get(c) != track[c]}
        if not changed:
            updated += came_back  # a return alone is still a change to report
            if came_back:
                note(track, "returned")
            continue  # an unchanged playlist must report 'nothing changed'
        # Metadata ONLY - never status, content_id nor staging_file_path.
        conn.execute(
            "UPDATE event_tracks SET "
            + ", ".join(f"{column} = ?" for column in changed)
            + ", updated_at = ? WHERE id = ?",
            (*changed.values(), now, track["id"]),
        )
        updated += 1
        renamed = {"title", "artist"} & changed.keys()
        note(
            track,
            "returned" if came_back else "updated",
            {key: track[key] for key in ("title", "artist")} if renamed else None,
        )

    added = 0
    for track_id, meta in playlist.items():
        if track_id in carried:
            continue
        # add_track's own rule sets added_after_apply on an applied event, so
        # the import lands in the existing 11.2 delta / re-apply flow with no
        # new way for a track to reach Rekordbox.
        row = add_track(
            conn,
            event,
            spotify_track_id=track_id,
            resolver=lambda tid, meta=meta: meta,
            origin="playlist",
        )
        added += 1
        note(row, "added")
    return {
        "added": added,
        "updated": updated,
        "removed": removed,
        "changes": changes,
        "set_aside": len(
            {
                track["spotify_track_id"]
                for track in tracks
                if track["status"] in ("ignored", "removed")
                and track["spotify_track_id"] in playlist
            }
        ),
    }


# --- matching (5.7 event flavor) ---------------------------------------------------


def match_event_tracks(conn, event, cache, storage_root) -> list[dict]:
    """Run the 5.3 matcher over the event's pending tracks.

    Event flavor (5.7): 'ambiguous' STAYS 'ambiguous' (never the library
    'conflict'), and NO default tag is attached to tracks - the event tag
    is applied to CONTENT at apply time only.
    """
    # streaming references can never be the local file a track needs
    rows = cache.get(storage_root)
    candidates = [r for r in rows if local_candidate(r)]
    known = {str(r["content_id"]) for r in candidates}
    lost = {str(r["content_id"]): r for r in rows if r.get("file_missing")}
    now = _now()
    out = []
    for track in list_event_tracks(conn, event["id"]):
        if track["status"] not in REMATCHED_STATUSES or (
            # an unplugged drive says nothing of its files: still linked
            track["status"] == "matched"
            and missing_service.away(lost.get(str(track["content_id"])), storage_root)
        ):
            out.append(track)
            continue
        chosen = track["chosen_content_id"]
        if chosen is not None:
            # settled by the user (choose_match): never scored again
            found = chosen in known
            settled = {
                "status": "matched" if found else "missing",
                "content_id": chosen if found else None,
                "confidence": 100 if found else None,
            }
            conn.execute(
                "UPDATE event_tracks SET status = ?, content_id = ?, confidence = ?,"
                " updated_at = ? WHERE id = ?",
                (*settled.values(), now, track["id"]),
            )
            out.append({**track, **settled})
            continue
        if source_identity.exact_source(track) or track.get("selected_local_path"):
            path = source_identity.known_file(conn, track)
            candidate = next((r for r in candidates if path and r.get("file_path") and
                              resolve_stored_path(r["file_path"], storage_root) == Path(path)), None)
            if path is None and not track.get("selected_local_path"):
                # Second identity proof after provenance: an equal ISRC under
                # the matcher's duration guard. Fuzzy stays forbidden here, so
                # a remix (its own ISRC) never lands on its original.
                content_id = find_recording(track, candidates)
                if content_id is not None:
                    candidate = {"content_id": content_id}
            status = "matched" if candidate else "ready" if path else "missing"
            content_id = candidate["content_id"] if candidate else None
            confidence = 100 if candidate or path else None
            conn.execute(
                "UPDATE event_tracks SET status = ?, content_id = ?, confidence = ?, staging_file_path = ?, updated_at = ? WHERE id = ?",
                (status, content_id, confidence, path, now, track["id"]),
            )
            out.append({**track, "status": status, "content_id": content_id, "confidence": confidence, "staging_file_path": path})
            continue
        result = match(
            {
                "title": track["title"],
                "artist": track["artist"],
                "duration_ms": track["duration_ms"],
                "isrc": track["isrc"],
            },
            candidates,
        )
        conn.execute(
            "UPDATE event_tracks SET status = ?, content_id = ?, confidence = ?,"
            " updated_at = ? WHERE id = ?",
            (result.status, result.content_id, result.confidence, now, track["id"]),
        )
        out.append(
            {
                **track,
                "status": result.status,
                "content_id": result.content_id,
                "confidence": result.confidence,
            }
        )
    return out


def settled_status(track) -> str:
    """Leaving the playlist is a signal on top of a state, not a state: where
    the track stood is still where it stands."""
    if track["status"] == "removed_upstream":
        return track["prior_status"] or "missing"
    return track["status"]


def _real_path(path, folders: dict) -> Path:
    """``path`` with its links followed. ``folders`` remembers the parents: a
    set sits in one or two folders, and each part of a path is one more read
    on a slow drive."""
    path = Path(path)
    if path.parent not in folders:
        folders[path.parent] = path.parent.resolve()
    real = folders[path.parent] / path.name
    return real.resolve() if real.is_symlink() else real


def choose_match(conn, track, content_id: str | None) -> None:
    """The user settles which collection entry a track is, or that none of
    them is (None). Kept in chosen_content_id so the next automatic match,
    which re-scores every unapplied row, does not undo the answer.

    'None of them' can be taken back from 'ready' too: a track that has a file
    of its own is claimed right after, and the answer must stay reversible."""
    undone = track["status"] == "ready" and track["chosen_content_id"] == ""
    if track["status"] not in REMATCHED_STATUSES and not undone:
        raise ValueError(f"track {track['id']} is {track['status']!r}: nothing to choose")
    conn.execute(
        "UPDATE event_tracks SET status = ?, content_id = ?, confidence = ?,"
        " selected_local_path = NULL, selected_local_sha256 = NULL,"
        " chosen_content_id = ?, updated_at = ? WHERE id = ?",
        (
            "matched" if content_id else "missing",
            content_id,
            100 if content_id else None,
            content_id or "",
            _now(),
            track["id"],
        ),
    )


# --- staging claims (5.7 claim rule) -----------------------------------------------


def claim_staged_files(conn, event) -> list[dict]:
    """Scan the staging dir (bounded, relink.iter_audio_files) and claim
    files for 'missing' tracks -> staging_file_path + status 'ready'.

    Claim rule (5.7): one staged file may be shared by two event tracks
    ONLY when both carry the SAME non-empty ISRC; otherwise first claimant
    (by row id, deterministic) wins and the other track stays 'missing'.

    A claimable row that ALREADY holds an existing staged file needs no
    scoring - it is its file (adopt_staged_files below): the dual of
    staging.reclassify_stale_ready, which demotes the opposite state.
    """
    staging = Path(event["staging_dir"]) if event["staging_dir"] else None
    if staging is None or not staging.is_dir():
        return []
    tracks = list_event_tracks(conn, event["id"])
    # real path -> ISRC of the claiming track ('' = unshareable claim). Real: a
    # download is recorded with its links followed, a scan is not, and one file
    # under two names would be taken twice.
    folders: dict = {}
    claims: dict[Path, str] = {}
    for track in tracks:
        if track["staging_file_path"]:
            claims.setdefault(_real_path(track["staging_file_path"], folders), _isrc(track["isrc"]))
    files = relink.read_files([staging])
    now = _now()
    claimed = []
    for track in tracks:
        if track["status"] not in CLAIMABLE_STATUSES:
            continue
        if track.get("chosen_content_id"):
            continue
        if source_identity.exact_source(track) or track.get("selected_local_path"):
            path = source_identity.known_file(conn, track)
            if path:
                conn.execute("UPDATE event_tracks SET status = 'ready', staging_file_path = ?, confidence = 100, updated_at = ? WHERE id = ?", (path, now, track["id"]))
                claimed.append({**track, "status": "ready", "staging_file_path": path, "confidence": 100})
            continue
        if staged_file_ok(track["staging_file_path"]):
            conn.execute(
                "UPDATE event_tracks SET status = 'ready', confidence = 100,"
                " updated_at = ? WHERE id = ?",
                (now, track["id"]),
            )
            claimed.append({**track, "status": "ready", "confidence": 100})
            continue
        want = {
            "title": track["title"],
            "artist": track["artist"],
            "isrc": track["isrc"],
        }
        scored = sorted(
            ((relink.score_candidate(want, file), str(file[0])) for file in files),
            key=lambda pair: (-pair[0], pair[1]),
        )
        isrc = _isrc(track["isrc"])
        for score, path in scored:
            if score <= 0:
                break  # sorted desc: nothing scorable remains
            real = _real_path(path, folders)
            holder = claims.get(real)
            if holder is not None and not (isrc and holder == isrc):
                continue  # held by a different/empty-ISRC track: not shareable
            claims.setdefault(real, isrc)
            conn.execute(
                "UPDATE event_tracks SET staging_file_path = ?, status = 'ready',"
                " confidence = ?, updated_at = ? WHERE id = ?",
                (path, score, now, track["id"]),
            )
            claimed.append(
                {
                    **track,
                    "staging_file_path": path,
                    "status": "ready",
                    "confidence": score,
                }
            )
            break
    return claimed


def adopt_staged_files(conn, event) -> list[dict]:
    """Adopt every audio file under the staging dir that NO track references
    (event-staged-file-adoption): one row per file, metadata read from the
    file's own tags through rb_write.audio_metadata.

    Runs AFTER claim_staged_files so a file that satisfies a track already
    in the event is consumed by that track, never adopted as a near-
    duplicate. The row is inserted 'missing' - not 'ready' - so the
    automatic matcher gets its chance first: a file the user already owns
    lands 'matched' on the existing collection entry instead of importing a
    second copy of the same music, and only what matches nothing is claimed
    back to 'ready' by the trailing claim. The staged path IS set at insert:
    it is what keeps the file referenced (no second adoption on the next
    claim, whatever the outcome, crash in between included).

    Title fallback (owner decision): the COMPLETE file name, extension
    included, with the artist left unset - never a guess parsed out of it.
    """
    staging = Path(event["staging_dir"]) if event["staging_dir"] else None
    if staging is None or not staging.is_dir():
        return []
    # An 'ignored' row keeps its staged path for exactly this reason: a file
    # the user rejected stays referenced, so it is never re-adopted.
    folders: dict = {}
    referenced = {
        _real_path(track["staging_file_path"], folders)
        for track in list_event_tracks(conn, event["id"])
        if track["staging_file_path"]
    }
    now = _now()
    adopted = []
    for path in sorted(relink.iter_audio_files([staging])):
        if _real_path(path, folders) in referenced:
            continue
        meta = audio_metadata(path)  # {} on an unreadable file: name fallback
        title = meta.get("title")
        cur = conn.execute(
            "INSERT INTO event_tracks (event_id, title, artist, duration_ms,"
            " isrc, staging_file_path, status, origin, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, 'missing', 'adopted', ?)",
            (
                event["id"],
                title or path.name,
                meta.get("artist") if title else None,
                meta.get("duration_ms"),
                meta.get("isrc"),
                str(path),
                now,
            ),
        )
        adopted.append(
            dict(
                conn.execute(
                    "SELECT * FROM event_tracks WHERE id = ?", (cur.lastrowid,)
                ).fetchone()
            )
        )
    return adopted


def unlisted_files(conn, event, storage_root, collection) -> list[str]:
    """Audio files of the event folder that nothing uses: the download of a
    track taken out, or replaced by another version. They stay until the user
    cleans up, so they are named instead of forgotten.

    The user may delete what is named here, so any doubt keeps a file out of
    the answer. ``collection`` is the snapshot, or None when it cannot be read:
    nothing is named then, since Rekordbox may play any of them."""
    staging = Path(event["staging_dir"]) if event["staging_dir"] else None
    if collection is None or staging is None or not staging.is_dir():
        return []
    try:
        event_delete.event_staging(event, storage_root)
    except event_delete.EventMigrationError:
        return []  # a link, or a folder that is not ours: nothing to clean there
    files = {str(path): _file_id(path) for path in relink.iter_audio_files([staging])}
    if not files:
        return []
    names = {_same_name(path) for path in files}
    tracks = [t for t in list_event_tracks(conn, event["id"]) if t["status"] != "removed"]
    linked = {str(t["content_id"]) for t in tracks if t["content_id"]}
    used, playable = set(), set()
    # any entry, not only those of the list: a track can be out of the event
    # while Rekordbox still plays its file
    for row in collection:
        content_id, path = str(row["content_id"]), row.get("file_path")
        if path and (content_id in linked or _same_name(path) in names):
            entry_file = _file_id(resolve_stored_path(path, storage_root))
            if entry_file:
                used.add(entry_file)
                playable.add(content_id)
    # an exact recording is shared in place between events and the library
    used.update(event_delete.outside_uses(conn, event["id"], names)[1])
    own = []
    for track in tracks:
        status = settled_status(track)
        # once linked, the track plays the file of its entry, applied or not,
        # as long as that file is there. An adopted duplicate says itself, under
        # its row, what becomes of its own, but only until it is applied.
        plays_entry = str(track["content_id"]) in playable and (
            status == "applied" or (status == "matched" and track["origin"] != "adopted")
        )
        if not plays_entry:
            own += [track[key] for key in ("staging_file_path", "selected_local_path") if track[key]]
    used.update(_file_id(path) for path in own)
    # None: a file that went away meanwhile, or that cannot be told apart
    return sorted(path for path, file in files.items() if file and file not in used)


def file_mark(path) -> str:
    """Tells a file from another put at the same place since it was shown."""
    info = os.lstat(path)
    return f"{info.st_ino}-{info.st_size}-{info.st_mtime_ns}"


def trash_unlisted(conn, event, storage_root, collection, files, *, consent=False) -> dict:
    """Finish a cleanup: the named files, a mark by path, go to the Trash if,
    checked again now, they are the same and still nothing uses them. One that
    went away meanwhile is not an error, which is also what lets the user agree
    to a permanent deletion half way through."""
    free = set(unlisted_files(conn, event, storage_root, collection))
    left = [path for path in files if os.path.lexists(path)]
    if any(path not in free or file_mark(path) != files[path] for path in left):
        raise StaleSnapshotError("the files of the event folder changed; review them again")
    how = {delete_file(path, consent_to_permanent_delete=consent) for path in left}
    return {"removed_files": left, "permanently": "deleted_permanently" in how}


# --- apply (5.7 + 11.2 delta reapply) ----------------------------------------------


def recompute_event_status(statuses) -> str:
    """11.2: 'applied' when no matched/ready/missing/ambiguous remain."""
    if any(status in PENDING_STATUSES for status in statuses):
        return "partially_applied"
    return "applied"


def _xml_snapshot(db_path: Path, staging_dir):
    """Snapshot masterPlaylists6.xml (next to master.db) BEFORE mutating.

    LinkWrite disables the optional post-commit XML writer. Preserve the
    staging copy for compatibility and the recovery backup. Rekordbox
    reconciles the playlists from the database (POC 05).
    """
    xml_path = Path(db_path).with_name(XML_NAME)
    if not xml_path.exists():
        return xml_path, None
    data = xml_path.read_bytes()
    staging = Path(staging_dir) if staging_dir else None
    if staging is not None and staging.is_dir():
        (staging / (XML_NAME + ".bak")).write_bytes(data)
    return xml_path, data


def apply_event(
    conn,
    db_path,
    backups_root,
    cache,
    storage_root,
    event,
    *,
    track_ids=None,
    reviewed_identities=None,
    only_delta=False,
    retention: int = 20,
    app_db_path=None,
) -> dict:
    """Apply the event inside ONE mutate() unit-of-work (5.7, 11.2).

    matched -> tag the existing content; ready -> tag the entry of the staged
    file, created unless this file or this recording already has one
    (rb_write.import_recording); applied tracks reset their 11.2 delta flag.

    The 11.2 delta IS the matched/ready set: an applied row leaves it
    (status 'applied'), so a reapply naturally picks up BOTH rows added
    after the apply and rows that became matched/ready after it (owner bug
    report 2026-07-07: a track matched post-apply must be reappliable).
    ``only_delta`` only tightens the no-op check; reapply with nothing
    applicable is a strict no-op checked BEFORE mutate() so no backup is
    wasted.

    ``track_ids`` are the tracks the user reviewed: any other one waits.

    All or nothing: a track that cannot be sent any more stops the whole
    apply (StaleSnapshotError), and is 'missing' in the list read next.
    """
    event = get_event(conn, event["id"])
    if event["status"] not in APPLIED_EVENT_STATUSES:  # once sent, its tag is its own
        check_event_name(conn, event["name"], event["id"])
        if event["default_tag"] != event["name"]:
            check_event_name(conn, event["default_tag"], event["id"])
    db_path = Path(db_path)
    tracks = list_event_tracks(conn, event["id"])
    applicable = [
        t for t in tracks
        if t["status"] in ("matched", "ready") and (track_ids is None or t["id"] in track_ids)
    ]
    reviewed = {track["id"] for track in applicable}
    collection = list(cache.get(storage_root)) if applicable else []
    current = {str(row["content_id"]): row for row in collection}
    for track in applicable:
        source_identity.check_review(track, current, reviewed_identities, allow_missing=True)
    invalid_matches = []
    for track in applicable:
        if track["status"] != "matched":
            continue
        content = current.get(str(track["content_id"]))
        if not source_identity.valid_link(conn, track, content, storage_root):
            if out := missing_service.away(content, storage_root):
                raise ConflictError(out["reason"])  # still linked: the drive has to come back
            conn.execute("UPDATE event_tracks SET status = 'missing', content_id = NULL, confidence = NULL WHERE id = ?", (track["id"],))
            track["status"] = "missing"
            invalid_matches.append(track["id"])
    # staged-file-integrity: a track whose file vanished, or whose entry changed,
    # goes back to 'missing' BEFORE any Rekordbox write. The rest is not sent
    # without it: the user agreed to the whole list, and reviews the new one.
    if invalid_matches + reclassify_stale_ready(conn, "event_tracks", applicable):
        raise StaleSnapshotError("Some reviewed tracks are no longer available. Nothing was written.")
    if not applicable and (only_delta or event["status"] in APPLIED_EVENT_STATUSES):
        return {"noop": True, "applied": 0, "event_status": event["status"]}

    xml_path, xml_bytes = _xml_snapshot(db_path, event["staging_dir"])
    applied: list[tuple[int, str]] = []
    rotation = BackupRotation()
    event_status = recompute_event_status(
        track["status"] for track in tracks if track["id"] not in reviewed
    )
    with link_recovery.LinkWrite(
        conn, storage_root, kind="event", event=event["id"], status=event_status,
        now=_now(), links=applied,
    ) as change:
        with mutate(
            db_path,
            backups_root,
            retention=retention,
            # Freshness guard when the snapshot that produced the matches is
            # known; None (cache never read / invalidated) skips the guard.
            expected_fingerprint=cache.current_fingerprint,
            open_db=open_rekordbox,
            invalidate_cache=cache.invalidate,
            app_db_path=app_db_path,
            rotation=rotation,
            link_write=change,
            backup_files=[xml_path] if xml_bytes is not None else (),
            backup_reason="event_reapply" if only_delta else "event_apply",
        ) as db:
            tag = find_or_create_mytag(db, event["default_tag"], SITUATION_CATEGORY)
            folder = ensure_playlist_folder(db, EVENT_FOLDER_NAME)
            # REPAIR path on reapply - never a duplicate (5.7/11.2).
            playlist = create_or_repair_smart_playlist(db, event["name"], folder.ID, tag.ID)
            tag_id, playlist_id = str(tag.ID), str(playlist.ID)
            change.plan["playlist"] = playlist_id
            change.plan["tag"] = tag_id
            for track in applicable:
                source_identity.require_current_audio(conn, track, current, storage_root, reviewed_identities)
                if track["status"] == "ready":
                    content_id = import_recording(db, track, collection, storage_root)
                else:
                    content_id = str(track["content_id"])
                tag_content(db, content_id, tag_id)  # the event tag - nothing else (5.7)
                applied.append((track["id"], content_id))
        if xml_bytes is not None and xml_path.read_bytes() != xml_bytes:
            xml_path.write_bytes(xml_bytes)  # byte-identical restore (SPEC-01 1.6)

    rotation.finish()
    return {
        "noop": False,
        "applied": len(applied),
        "event_status": event_status,
        "tag_id": tag_id,
        "playlist_id": playlist_id,
    }


# --- exact delete planning and retained-track migration ----------------------------


def _staging_files(staging_dir, cap: int = 10_000) -> list[Path]:
    return event_delete._staging_files(staging_dir, cap=cap)



def delete_event(
    conn,
    db_path,
    backups_root,
    cache,
    storage_root,
    event,
    *,
    dry_run: bool = True,
    plan=None,
    consent_to_permanent_delete: bool = False,
    retention: int = 20,
    app_db_path=None,
) -> dict:
    return event_delete.delete_event(
        conn,
        db_path,
        backups_root,
        cache,
        storage_root,
        event,
        dry_run=dry_run,
        plan=plan,
        consent_to_permanent_delete=consent_to_permanent_delete,
        retention=retention,
        app_db_path=app_db_path,
    )
