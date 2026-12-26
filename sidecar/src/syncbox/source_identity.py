"""Shared eligibility for automatically associating exact linked recordings."""

import hashlib
import json
import os
import stat
from pathlib import Path

from syncbox import matching
from syncbox.safety.mutate import StaleSnapshotError
from syncbox.safety.paths import resolve_stored_path


def review_identity(track, content) -> str | None:
    """Bind the requested track to its recording and the file at review time.

    Listing a library must not read every audio stream. Hash the stat fields
    with the metadata here, keeping nanosecond timestamps out of JS numbers.
    Explicit file choices still require their full content hash at apply.
    """
    if track["status"] == "ready":
        content = {}
        path = track.get("staging_file_path")
    elif track["status"] in ("matched", "imported") and content and matching.local_candidate(content):
        path = content.get("resolved_path") or content.get("file_path")
    else:
        return None
    if not path:
        return None
    try:
        info = Path(path).stat()
    except OSError:
        return None
    if not stat.S_ISREG(info.st_mode):
        return None

    metadata = ("title", "artist", "duration_ms", "isrc")
    requested = metadata + (
        "id", "status", "source_id", "spotify_track_id", "source_provider", "source_item_id",
        "chosen_content_id", "match_method", "selected_local_path", "selected_local_sha256",
    )
    linked = metadata + ("content_id", "content_uuid", "remixer", "file_path")
    identity = (
        [track.get(key) for key in requested],
        [content.get(key) for key in linked],
        str(path), info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns,
    )
    return hashlib.sha256(json.dumps(identity).encode()).hexdigest()


def check_review(track, current, identities, *, allow_missing=False):
    """A vanished file still follows the library or event missing-file policy."""
    if identities is None:
        return
    actual = review_identity(track, current.get(str(track["content_id"])))
    if actual is None and allow_missing:
        return
    if actual is None or actual != identities.get(track["id"]):
        raise StaleSnapshotError("The reviewed recording or its file changed.")


def file_identity(path):
    """Return the identity of the readable file still present at this path."""
    try:
        if path is not None and path.is_file():
            with path.open("rb") as audio:
                if audio.read(1):
                    info = os.fstat(audio.fileno())
                    if os.path.samestat(info, path.stat()):
                        return [info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns]
    except OSError:
        pass
    return None


def selected_tracks(conn) -> list[dict]:
    """The tracks bound to one recording, by the user or by their link."""
    return [
        dict(row)
        for query in (
            "SELECT * FROM library_tracks WHERE selected_local_path IS NOT NULL",
            ("SELECT * FROM event_tracks WHERE selected_local_path IS NOT NULL "
             "OR source_provider IN ('deezer','youtube','soundcloud')"),
        )
        for row in conn.execute(query)
    ]


def preserves_selections(conn, losers, keeper, storage_root, *, selected=None):
    """Keep local file choices and provider-specific recording constraints intact.
    ``selected``: selected_tracks(conn), when many groups are checked in a row."""
    removed = set(losers)
    for track in selected_tracks(conn) if selected is None else selected:
        if track["content_id"] not in removed and track.get("chosen_content_id") not in removed:
            continue
        if track.get("chosen_content_id") in removed:
            track = {**track, "chosen_content_id": keeper["content_id"]}
        if not valid_link(conn, track, keeper, storage_root):
            return False
    return True


def available_path(row, storage_root):
    """Recheck the volume at write time, independently of the DB fingerprint."""
    if not row or not matching.local_candidate(row):
        return None
    path = row.get("resolved_path")
    if not path and row.get("file_path"):
        path = resolve_stored_path(row["file_path"], storage_root)
    if not path or not Path(path).is_file():
        return None
    try:
        with Path(path).open("rb") as audio:
            return Path(path) if audio.read(1) else None
    except OSError:
        return None


def valid_link(conn, track, content, storage_root):
    path = available_path(content, storage_root)
    if path is None:
        return False
    if track.get("selected_local_path"):
        return eligible_file(conn, track, path)
    if track.get("chosen_content_id") is not None:
        return track["chosen_content_id"] == str(content["content_id"])
    if track.get("match_method") == "manual":
        return True
    if exact_source(track):
        return matching.find_recording(track, [content]) is not None or eligible_file(
            conn, track, path
        )
    # the labels choose a version, they do not undo one Rekordbox already has
    return track["status"] == "imported" or not matching.conflicting_versions(track, content)


def require_current_audio(conn, track, current, storage_root, identities=None):
    """The backup may have taken minutes since preflight. Recheck before writing."""
    if track["status"] == "ready":
        valid = eligible_file(conn, track, track.get("staging_file_path"))
    else:
        content = current.get(str(track["content_id"]))
        valid = valid_link(conn, track, content, storage_root)
    if not valid:
        raise StaleSnapshotError(
            "The audio selection changed during preparation. Retry the operation."
        )
    check_review(track, current, identities)


def exact_source(track):
    return track.get("source_provider") in {"deezer", "youtube", "soundcloud"}


def eligible_file(conn, track, path):
    if not path or Path(path).is_symlink() or not Path(path).is_file():
        return False
    path = Path(path).resolve()
    selected = track.get("selected_local_path")
    if selected:
        if Path(selected).resolve() != path or not track.get("selected_local_sha256"):
            return False
        try:
            with path.open("rb") as audio:
                return (
                    hashlib.file_digest(audio, "sha256").hexdigest()
                    == track["selected_local_sha256"]
                )
        except OSError:
            return False
    if not exact_source(track):
        return True
    for job in conn.execute(
        "SELECT published_path, published_sha256 FROM acquisition_jobs "
        "WHERE provider = ? AND effective_source_item_id = ? AND phase IN ('publishing', 'published')",
        (track["source_provider"], track.get("source_item_id")),
    ):
        if (
            not job["published_path"]
            or not job["published_sha256"]
            or Path(job["published_path"]).resolve() != path
        ):
            continue
        try:
            with path.open("rb") as audio:
                if (
                    hashlib.file_digest(audio, "sha256").hexdigest()
                    == job["published_sha256"]
                ):
                    return True
        except OSError:
            continue
    return False


def known_file(conn, track):
    for path in (track.get("staging_file_path"), track.get("selected_local_path")):
        if eligible_file(conn, track, path):
            return str(Path(path).resolve())
    if track.get("selected_local_path") or not exact_source(track):
        return None
    for job in conn.execute(
        "SELECT published_path FROM acquisition_jobs WHERE provider = ? AND effective_source_item_id = ? "
        "AND phase IN ('publishing', 'published') ORDER BY id DESC",
        (track["source_provider"], track.get("source_item_id")),
    ):
        if eligible_file(conn, track, job["published_path"]):
            return str(Path(job["published_path"]).resolve())
    return None


def relocate_provenance(conn, source, destination, *, collection_content_id=None):
    """Carry verified associations across an already verified managed-file move."""
    source, destination = Path(source).resolve(), Path(destination).resolve()
    if not destination.is_file():
        return
    with destination.open("rb") as audio:
        digest = hashlib.file_digest(audio, "sha256").hexdigest()
    conn.execute("SAVEPOINT relocate_source_provenance")
    try:
        identities = set()
        for job in conn.execute(
            "SELECT id, provider, effective_source_item_id, published_path, published_sha256 FROM acquisition_jobs WHERE published_path IS NOT NULL"
        ):
            if (
                Path(job["published_path"]).resolve() == source
                and job["published_sha256"] == digest
            ):
                conn.execute(
                    "UPDATE acquisition_jobs SET published_path = ?, output_path = ? WHERE id = ?",
                    (str(destination), str(destination), job["id"]),
                )
                if collection_content_id is not None:
                    # Retained audio now belongs to the collection; its proof must
                    # survive the event/event-track ON DELETE CASCADE actions.
                    conn.execute(
                        "UPDATE acquisition_jobs SET scope = 'collection', ref = ?, "
                        "event_id = NULL, event_track_id = NULL WHERE id = ? AND scope = 'event'",
                        (str(collection_content_id), job["id"]),
                    )
                identities.add((job["provider"], job["effective_source_item_id"]))
        for table in ("event_tracks", "library_tracks"):
            for row in conn.execute(
                f"SELECT id, selected_local_path, staging_file_path FROM {table} "
                "WHERE selected_local_sha256 = ? AND selected_local_path IS NOT NULL",
                (digest,),
            ):
                if Path(row["selected_local_path"]).resolve() != source:
                    continue
                staging = row["staging_file_path"]
                if staging and Path(staging).resolve() == source:
                    staging = str(destination)
                conn.execute(
                    f"UPDATE {table} SET selected_local_path = ?, staging_file_path = ? WHERE id = ?",
                    (str(destination), staging, row["id"]),
                )
        for provider, item_id in identities:
            for row in conn.execute(
                "SELECT id, staging_file_path FROM event_tracks WHERE source_provider = ? "
                "AND source_item_id = ? AND selected_local_path IS NULL AND staging_file_path IS NOT NULL",
                (provider, item_id),
            ):
                if Path(row["staging_file_path"]).resolve() == source:
                    conn.execute(
                        "UPDATE event_tracks SET staging_file_path = ? WHERE id = ?",
                        (str(destination), row["id"]),
                    )
        conn.execute("RELEASE relocate_source_provenance")
    except BaseException:
        conn.execute("ROLLBACK TO relocate_source_provenance")
        conn.execute("RELEASE relocate_source_provenance")
        raise
