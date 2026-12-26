"""Resolve user-initiated previews without accepting a path or a remote URL."""

from pathlib import Path

from starlette.responses import FileResponse

from syncbox import acquisition, provider_http, source_identity
from syncbox.server import WEBVIEW_ORIGINS


_MEDIA = {
    ".wav": "audio/wav", ".wave": "audio/wav", ".aiff": "audio/aiff", ".aif": "audio/aiff",
    ".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".aac": "audio/aac", ".flac": "audio/flac",
    ".ogg": "audio/ogg", ".opus": "audio/ogg",
}
_ORIGINS = {*WEBVIEW_ORIGINS, "http://localhost:5173", "http://127.0.0.1:5173"}


def _local_file(deps, scope, ref):
    if scope == "collection" and deps.db_path and deps.storage_root:
        rows = deps.cache().get(deps.storage_root)
        row = next((item for item in rows if str(item["content_id"]) == ref), None)
        return source_identity.available_path(row, deps.storage_root)

    table = {"library": "library_tracks", "event": "event_tracks"}.get(scope)
    if not table or not ref.isdecimal() or len(ref) > 19:
        return None
    row = deps.conn.execute(
        f"SELECT staging_file_path FROM {table} WHERE id = ? AND "
        "CASE WHEN status IN ('ignored', 'removed_upstream') THEN prior_status ELSE status END = 'ready'",
        (ref,),
    ).fetchone()
    return Path(row[0]) if row and row[0] else None


def local(deps, request, body):
    """Release the database lock before Starlette streams the requested byte range."""
    if request.headers.get("origin") not in _ORIGINS:
        return 403, {"error": "forbidden"}
    params = request.path_params
    try:
        path = _local_file(deps, params["scope"], params["ref"])
        if path and path.is_absolute() and not path.is_symlink() and path.is_file():
            media = _MEDIA.get(path.suffix.lower())
            if media and path.stat().st_size:
                return FileResponse(path, media_type=media, headers={"X-Content-Type-Options": "nosniff"})
    except OSError:
        pass  # The volume may have disappeared since the row was shown.
    return 404, {"error": "not_found"}


def deezer(deps, request, body):
    """Look up only the exact Deezer item. Signed preview URLs expire."""
    item = request.path_params["item"]
    try:
        found = acquisition._deezer_api_get(f"/track/{item}")
        if str(found.get("id")) == str(item):
            url = provider_http.deezer_preview_url(found.get("preview"))
            if url:
                return {"url": url}
    except (OSError, ValueError, RuntimeError):
        pass
    return 404, {"error": "not_found"}
