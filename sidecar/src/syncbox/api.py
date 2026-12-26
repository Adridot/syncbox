"""REST API layer over the M1-M3 services, wired into server.create_app
(SPEC-UNIFIED 6.3 transport, 5.10/F9 doctor, 5.4 dedup scan, 11.2/11.3).

Concurrency model (deliberately simple and correct for a single-user
loopback app):
- Handler bodies are plain sync functions executed via
  run_in_threadpool under ONE app-wide lock (Deps.lock): the asyncio loop
  is never blocked, so the canonical /events SSE stream keeps flowing
  while a long job (sync, apply, dedup scan) runs;
- handlers that wait on the network or decode audio (Spotify sync, imports,
  performance titles, duplicate scan) take the lock only around their DB
  sections, so the rest of the app keeps answering meanwhile;
- every write and every slow read leaves one timed line in the log;
- long jobs publish REAL progress on the JobBus from the worker thread via
  anyio.from_thread.run - 'job.progress' with pct derived from actual work
  units (F16: never faked), then 'job.done'.

Error contract (never a 500 for a domain failure; a real bug is logged and
answered as internal_error, so the UI never mistakes it for a dead engine):
- MutationBlockedError (Rekordbox running)      -> 423 + message_key;
- StaleSnapshotError (dry-run went stale)        -> 409 + rerun_dry_run;
- ConflictError (5.6 preconditions, state rules) -> 409;
- AnlzConsentRequired / PermanentDeleteConsentRequired -> 428 with the
  consent payload the UI needs to re-ask;
- KeyError/FileNotFoundError -> 404; ValueError/TypeError/re.error -> 400;
- Unreachable/URLError (offline, a site that is down) -> 502.

All master.db writes go through safety.mutate and rb_write helpers.
Duplicate resolution and untagged removal only change database references.
Physical cleanup of event artifacts has a separate preview and consent flow.
"""

import hashlib
import json
import logging
import random
import re
import shutil
import sqlite3
import tempfile
import threading
import time
import traceback
import urllib.error
import uuid as uuidlib
from collections import deque
from contextlib import ExitStack, contextmanager
from datetime import date, datetime, timezone
from functools import partial
from itertools import batched
from pathlib import Path

import anyio.from_thread
from starlette.concurrency import run_in_threadpool
from starlette.responses import FileResponse, JSONResponse
from starlette.routing import Route

from syncbox import (
    acquisition,
    appdb,
    dedup,
    event_delete,
    event_remove,
    events_service,
    library_service,
    link_imports,
    link_recovery,
    link_resolution,
    matching,
    missing_service,
    performances,
    previews,
    provider_http,
    repos,
    smartfixes_run,
    source_identity,
    untagged,
    web_audio,
)
from syncbox.library_service import ConflictError, MissingTagsError
from syncbox.missing_service import AnlzConsentRequired
from syncbox.music_links import LinkError
from syncbox.platform_os import (
    PermanentDeleteConsentRequired,
    delete_file,  # noqa: F401 - public compatibility for file-operation observers
)
from syncbox.rb import SnapshotCache, count_changed, count_rows, open_readonly
from syncbox.rb_write import (
    FILE_TYPE_BY_EXT,
    add_streaming_content,
    apply_tag_delta,
    audio_metadata,
    create_plain_playlist,
    ensure_playlist_folder,
    free_name,
    names_in_folder,
    open_rekordbox,
    reactivate_content,
    reassign_memberships,
    soft_delete_content,
)
from syncbox.safety import process_guard
from syncbox.safety.backup import (
    is_live,
    list_backups,
    live_digests,
    restore_backup,
    verify_backup,
)
from syncbox.safety.mutate import (
    BackupRotation,
    StaleSnapshotError,
    fingerprint,
    mutate,
)
from syncbox.safety.paths import (
    SYNC_DIR_NAME,
    resolve_stored_path,
)
from syncbox.safety.process_guard import MutationBlockedError
from syncbox.server import JobBus, OAuthCallbackPortInUseError, create_app
from syncbox.settings import DEFAULTS as SETTINGS_DEFAULTS
from syncbox.settings import Settings, validate_directory
from syncbox.spotify import (
    AUTHORIZATION_TIMEOUT_SECONDS,
    SPOTIFY_TRACK_PREFIX,
    TRACKS_PER_REQUEST,
    NotConnectedError,
    SpotifyApiError,
    SpotifyClient,
    iter_track_covers,
    resolve_track_meta,
)
from syncbox.staging import staged_file_ok

# Statuses a single-track re-match refuses to clobber: 'ignored' would
# silently unignore (D22 owns that transition), 'imported' is already in
# Rekordbox, 'ready' carries a claimed staging file, and
# 'removed_from_source' is the 5.6 sync verdict - re-matching would erase
# the marker (and, once 'missing', re-expose purchase links that 5.13
# excludes for removed_from_source); the next sync owns that transition.
_SETTLED = frozenset({"ignored", "imported", "ready", "removed_from_source"})

_SOURCE_PATCHABLE = ("name", "tags", "enabled")
log = logging.getLogger(__name__)


# --- wiring bag -------------------------------------------------------------------


class Deps:
    """Dependency bag for the API routes.

    ``conn`` is the manual-transaction app-DB connection from
    appdb.open_app_db. All configuration is read live from Settings, so a
    settings update takes effect on the next request without a restart; the
    snapshot cache is rebuilt when rekordbox_db_path changes.
    """

    def __init__(
        self,
        conn,
        *,
        bus: JobBus | None = None,
        spotify_auth=None,
        spotify_client=None,
        oauth_listener=None,
        cache=None,
        log_path=None,
        app_db_path=None,
        data_dir=None,
        secrets=None,
        acquisition_installer=None,
        acquisition_runner=None,
        link_resolver=None,
        web_audio_runner=None,
    ):
        self.conn = conn
        # File behind ``conn`` - needed by the all-data import (5.10), which
        # replaces the file and swaps the live connection. None (tests with
        # a bare conn) disables that route.
        self.app_db_path = app_db_path
        self.settings = Settings(conn)
        self.bus = bus if bus is not None else JobBus()
        self.spotify_auth = spotify_auth
        self.spotify_client = spotify_client
        self.oauth_listener = oauth_listener
        self.log_path = log_path
        self.data_dir = Path(
            data_dir or (Path(app_db_path).parent if app_db_path else ".")
        )
        self.secrets = secrets
        self.acquisition_installer = (
            acquisition_installer or acquisition.install_component
        )
        self.acquisition_runner = acquisition_runner or acquisition.run_deezer_download
        self.acquisition_worker = None
        self.link_import_worker = None
        self.link_resolver = link_resolver or link_resolution.resolve
        self.web_audio_runner = web_audio_runner or web_audio.run
        self.db_generation = 0
        self.lock = threading.RLock()
        # Latest read per target. Replacing the registry invalidates all reads.
        self.playlist_reads: dict[tuple[str, int], object] = {}
        self.performance_metadata_lock = threading.Lock()
        self.covers_lock = threading.Lock()
        self.covers_cut_short = False
        # set once, when the engine stops
        self.stopping = threading.Event()
        # one add-on at a time, while the rest of the app goes on
        self.install_lock = threading.Lock()
        # when Spotify was last asked for each track it did not know
        self.spotify_asked: dict[str, float] = {}
        # What the last check of an interrupted write found, for the UI: why it
        # is still blocked, or how it ended, until the engine stops.
        self.recovery_reason = None
        self.recovery_result = None
        # What a full check of a backup found, by its path, until the engine
        # stops: a copy can be damaged later, so it is never written down.
        self.checked_backups: dict[Path, dict] = {}
        self._injected_cache = cache  # tests inject a fake snapshot cache
        self._cache = None
        self._cache_db = None

    @property
    def db_path(self) -> str:
        return _expanduser(self.settings.get("rekordbox_db_path"))

    @property
    def storage_root(self) -> str:
        return _expanduser(self.settings.get("storage_root"))

    @property
    def backups_root(self) -> Path:
        return Path(self.storage_root) / SYNC_DIR_NAME / "backups"

    @property
    def retention(self) -> int:
        return self.settings.get("backup_retention")

    def cache(self):
        if self._injected_cache is not None:
            return self._injected_cache
        db = self.db_path
        if self._cache is None or self._cache_db != db:
            self._cache = SnapshotCache(db)
            self._cache_db = db
        return self._cache


def recover_links(deps: Deps) -> str:
    """Reconcile a previous write before allowing new writes to either database."""
    with deps.lock:
        if not link_recovery.pending(deps.conn):
            return "clean"
        # A provider response obtained before the repair is no longer current.
        # Workers reopen their handles and reclaim interrupted jobs on resume.
        deps.db_generation += 1
        deps.cache().invalidate()
        operation = link_recovery.describe(deps.conn)
        try:
            outcome, reason = link_recovery.recover(deps.conn, deps.db_path, deps.storage_root)
        except Exception as exc:  # noqa: BLE001 - keep explicit restore available if verification fails
            # A verifier failure must leave the restore endpoint reachable.
            log.error("Could not verify interrupted links (%s)", link_recovery.where(exc))
            outcome, reason = "blocked", "unreadable"
        deps.recovery_reason = reason
        if outcome != "blocked":
            _settled(deps, outcome, operation)
        return outcome


def _settled(deps: Deps, state: str, operation: dict, **counts) -> None:
    """Keep how an interrupted write ended for the UI, and in the log. There,
    which one it was, without its name or its titles."""
    deps.recovery_reason = None
    deps.recovery_result = {"state": state, "reason": None, **counts, **operation}
    log.info(
        "Interrupted write settled state=%s kind=%s event_id=%s at=%s tracks=%d%s",
        state, operation["kind"], operation["event_id"], operation["at"], operation["tracks"],
        "".join(f" {key}={n}" for key, n in counts.items()),
    )


def _recovery_status(deps: Deps) -> dict:
    """The interrupted write the UI has to explain, still open or just settled."""
    if link_recovery.pending(deps.conn):
        reason = deps.recovery_reason
        return {
            "link_recovery_pending": True,
            "link_recovery": {
                "state": "blocked" if reason else "pending",  # pending = not checked yet
                "reason": reason,
                **link_recovery.describe(deps.conn),
            },
        }
    return {"link_recovery": deps.recovery_result} if deps.recovery_result else {}


def _require_recovered_links(deps: Deps) -> None:
    if recover_links(deps) == "blocked":
        raise link_recovery.LinkRecoveryRequired(
            "Close Rekordbox, reconnect the original drive and check again. "
            "If the links still cannot be verified, review the paired backups in Settings."
        )


def _worker_ready(worker) -> bool:
    """Called under deps.lock. Even reconnecting would rewrite orphaned claims."""
    if link_recovery.pending(worker.deps.conn):
        return False
    if worker._conn is None or worker._generation != worker.deps.db_generation:
        worker._reconnect()
    return True


def _log_worker_failure(worker, name: str, exc) -> None:
    """Once for an error that lasts: twice a second, it would push the rest of
    the log out within an hour."""
    found = link_recovery.where(exc)
    if found != worker._failure:
        log.exception("%s worker iteration failed", name)
    worker._failure = found


def _close_worker_db(worker) -> None:
    """Release a worker's SQLite handle while paused or stopped."""
    if worker._conn is not None:
        worker._conn.close()
        worker._conn = None


class AcquisitionWorker:
    """Single persistent FIFO worker for queued acquisition jobs.

    Must be started only AFTER single-instance ownership is established
    (the exclusive API port bind in ``__main__.main``): requeueing every
    'running' job on startup is safe exactly because holding the port
    proves the claimant of those jobs is dead — that transfer is what
    expires its claim. The worker runs on its own app-DB connection so a
    download never holds ``deps.lock``; claims are single atomic
    ``BEGIN IMMEDIATE`` + ``UPDATE ... RETURNING`` transactions, FIFO by
    job id.
    """

    def __init__(self, deps: Deps, *, connect=None):
        self.deps = deps
        self.instance_id = uuidlib.uuid4().hex
        self.active = False
        self._connect = connect or (lambda: appdb.connect(deps.app_db_path))
        self._conn = None
        self._generation = deps.db_generation
        self._failure = None
        self._stop = threading.Event()
        self._thread = threading.Thread(
            target=self._run,
            name="syncbox-acquisition",
            daemon=True,
        )

    def start(self) -> None:
        with self.deps.lock:
            _worker_ready(self)
        self._thread.start()

    def _reconnect(self) -> None:
        # Backups and exports can contain claims made by the previous owner.
        _close_worker_db(self)
        self._conn = self._connect()
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            self._conn.execute(
                "UPDATE acquisition_jobs SET status = 'queued', "
                "claimed_by = NULL, claimed_at = NULL, "
                "error = 'resumed after sidecar restart', "
                "updated_at = datetime('now') WHERE status = 'running'"
            )
            self._conn.execute("COMMIT")
        except BaseException:
            self._conn.execute("ROLLBACK")
            raise
        self._generation = self.deps.db_generation

    def stop(self, timeout: float = 3) -> bool:
        self._stop.set()
        if (
            self._thread.ident is not None
            and self._thread is not threading.current_thread()
        ):
            self._thread.join(timeout)
        stopped = not self._thread.is_alive()
        if stopped:
            _close_worker_db(self)
        return stopped

    def _claim(self):
        """Atomically claim the oldest queued job; None when the queue is empty."""
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            row = self._conn.execute(
                "UPDATE acquisition_jobs SET status = 'running', error = NULL, "
                "claimed_by = ?, claimed_at = datetime('now'), "
                "updated_at = datetime('now') "
                "WHERE id = (SELECT id FROM acquisition_jobs "
                "            WHERE status = 'queued' ORDER BY id LIMIT 1) "
                "RETURNING id",
                (self.instance_id,),
            ).fetchone()
            self._conn.execute("COMMIT")
        except BaseException:
            self._conn.execute("ROLLBACK")
            raise
        return row["id"] if row is not None else None

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                with self.deps.lock:
                    job_id = self._claim() if _worker_ready(self) else None
                    self.active = job_id is not None
                if job_id is not None:
                    try:
                        _run_acquisition_job(
                            self.deps, job_id, conn=self._conn, cancelled=self._stop.is_set,
                            generation=self._generation,
                        )
                    finally:
                        with self.deps.lock:
                            self.active = False
                    continue
                self._failure = None
            except Exception as exc:
                _log_worker_failure(self, "acquisition", exc)
            self._stop.wait(0.5)


class LinkImportWorker:
    """One metadata worker, started after exclusive application ownership."""

    def __init__(self, deps, *, connect=None):
        self.deps = deps
        self.claimant = uuidlib.uuid4().hex
        self._connect = connect or (lambda: appdb.connect(deps.app_db_path))
        self._conn = None
        self._generation = deps.db_generation
        self._failure = None
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="syncbox-link-import", daemon=True)

    def start(self):
        with self.deps.lock:
            _worker_ready(self)
        self._thread.start()

    def _reconnect(self):
        _close_worker_db(self)
        self._conn = self._connect()
        self._conn.execute(
            "UPDATE event_link_imports SET state = 'queued', claimed_by = NULL "
            "WHERE state = 'resolving'"
        )
        self._generation = self.deps.db_generation

    def stop(self, timeout=3):
        self._stop.set()
        if self._thread.ident is not None:
            self._thread.join(timeout)
        stopped = not self._thread.is_alive()
        if stopped:
            _close_worker_db(self)
        return stopped

    def _cancelled(self, row, generation):
        if self._stop.is_set():
            return True
        with self.deps.lock:
            if generation != self.deps.db_generation or link_recovery.pending(self.deps.conn):
                return True
            current = self._conn.execute(
                "SELECT 1 FROM event_link_imports i JOIN events e ON e.id = i.event_id "
                "WHERE i.id = ? AND i.state = 'resolving' AND i.claimed_by = ? AND e.delete_phase IS NULL",
                (row["id"], self.claimant),
            ).fetchone()
            return current is None

    def _run(self):
        while not self._stop.is_set():
            try:
                with self.deps.lock:
                    row = link_imports.claim(self._conn, self.claimant) if _worker_ready(self) else None
                    generation = self._generation
                    client = self.deps.spotify_client
                    session = _spotify_session(self.deps) if row and row["source_provider"] == "spotify" else None
                    web_enabled = self.deps.settings.get("web_audio_enabled")
                self._failure = None
                if row is None:
                    self._stop.wait(.2)
                    continue
                def cancelled(row=row, generation=generation):
                    return self._cancelled(row, generation)

                def web_runner(request, *, web_enabled=web_enabled, **kwargs):
                    if not web_enabled:
                        raise LinkError("web_audio_component_disabled")
                    return self.deps.web_audio_runner(self.deps.data_dir, request, **kwargs)
                try:
                    manifest = self.deps.link_resolver(row["request_url"], spotify_client=client, web_runner=web_runner, cancelled=cancelled)
                    manifest = link_imports.normalized_manifest(manifest)
                    link_imports._json(manifest)
                    error = None
                except Exception as exc:  # noqa: BLE001 - resolve every claimed job to a terminal state
                    manifest, where = None, ""
                    if isinstance(exc, SpotifyApiError):
                        error = "provider_rate_limited" if exc.status_code == 429 else "spotify_collection_inaccessible"
                    elif isinstance(exc, NotConnectedError):
                        # the UI already translates this into "connect Spotify in Settings"
                        error = "spotify_authentication_required"
                    elif isinstance(exc, provider_http.Unreachable):
                        error = "provider_unreachable"
                    else:
                        text = str(exc)
                        coded = isinstance(exc, ValueError) and re.fullmatch(r"[a-z_]{1,100}", text)
                        error = text if coded else "provider_metadata_unavailable"
                        if not coded:
                            where = "\n" + "".join(traceback.format_tb(exc.__traceback__))
                    # neither the address nor a title: the log can be shared, and
                    # the message of an exception can quote them
                    log.warning(
                        "Link import refused provider=%s type=%s error=%s (%s)%s",
                        row["source_provider"], row["resource_type"], error, link_recovery.where(exc), where,
                    )
                with self.deps.lock:
                    if generation == self.deps.db_generation and not link_recovery.pending(self.deps.conn):
                        if row["source_provider"] == "spotify" and session != _spotify_session(self.deps):
                            manifest, error = None, "spotify_authentication_required"
                        link_imports.finish(self._conn, row["id"], self.claimant, manifest=manifest, error=error)
            except Exception as exc:
                _log_worker_failure(self, "link import", exc)
                self._stop.wait(.5)


def build_app(deps: Deps):
    """Assemble the full sidecar app: transport routes (server.create_app)
    plus the REST routes below, sharing one JobBus."""
    app = create_app(
        bus=deps.bus,
        routes=routes(deps),
    )
    app.state.deps = deps
    return app


# --- plumbing ---------------------------------------------------------------------


def _error_response(exc) -> JSONResponse | None:
    """Map domain errors to clean JSON responses; None -> a real bug, re-raise."""
    if isinstance(exc, link_recovery.LinkRecoveryRequired):
        return JSONResponse(
            {"error": "link_recovery_required", "message": str(exc)}, status_code=409
        )
    if isinstance(exc, LinkError):
        code = str(exc)
        status = 409 if any(part in code for part in ("conflict", "immutable", "not_ready", "not_retryable", "choice_required")) else 400
        return JSONResponse({"error": code, "message": code}, status_code=status)
    if isinstance(exc, MutationBlockedError):
        return JSONResponse(
            {
                "error": "mutation_blocked",
                "message_key": exc.message_key,
                "message": str(exc),
            },
            status_code=423,
        )
    if isinstance(exc, StaleSnapshotError):
        return JSONResponse(
            {"error": "stale_snapshot", "action": "rerun_dry_run", "message": str(exc)},
            status_code=409,
        )
    if isinstance(exc, MissingTagsError):
        return JSONResponse(
            {"error": "missing_tags", "tags": exc.tags, "message": str(exc)},
            status_code=409,
        )
    if isinstance(exc, ConflictError):
        return JSONResponse({"error": "conflict", "message": str(exc)}, status_code=409)
    if isinstance(exc, AnlzConsentRequired):
        return JSONResponse(
            {"error": "consent_required", "consent": "anlz", "message": str(exc)},
            status_code=428,
        )
    if isinstance(exc, PermanentDeleteConsentRequired):
        return JSONResponse(
            {
                "error": "consent_required",
                "consent": "permanent_delete",
                "message_key": exc.message_key,
                "path": str(exc.path),
                "message": str(exc),
            },
            status_code=428,
        )
    if isinstance(exc, NotConnectedError):
        return JSONResponse(
            {
                "error": "spotify_not_connected",
                "message": "Connect your Spotify account in Settings first.",
            },
            status_code=409,
        )
    if isinstance(exc, SpotifyApiError):
        return JSONResponse(
            {
                "error": "spotify_api_error",
                "status_code": exc.status_code,
                "message": str(exc),
                **({"error_code": exc.error_code} if exc.error_code else {}),
            },
            status_code=502,
        )
    # an HTTPError is an answer: a refusal is not "check your connection"
    if isinstance(
        exc, (provider_http.Unreachable, urllib.error.URLError)
    ) and not isinstance(exc, urllib.error.HTTPError):
        return JSONResponse(
            {"error": "provider_unreachable", "message": str(exc)}, status_code=502
        )
    if isinstance(exc, OAuthCallbackPortInUseError):
        return JSONResponse(
            {
                "error": "oauth_callback_port_in_use",
                "message": str(exc),
            },
            status_code=409,
        )
    if isinstance(exc, KeyError):
        message = str(exc.args[0]) if exc.args else "not found"
        return JSONResponse({"error": "not_found", "message": message}, status_code=404)
    if isinstance(exc, FileNotFoundError):
        return JSONResponse(
            {"error": "not_found", "message": str(exc)}, status_code=404
        )
    if isinstance(exc, event_delete.EventCleanupError):
        return JSONResponse({"error": exc.code, "message": str(exc)}, status_code=400)
    if isinstance(exc, events_service.EventNameTaken):
        return JSONResponse(
            {"error": "event_name_taken", "message": str(exc)}, status_code=400
        )
    if isinstance(exc, (ValueError, TypeError, re.error)):
        return JSONResponse(
            {"error": "invalid_request", "message": str(exc)}, status_code=400
        )
    return None


SLOW_REQUEST_SECONDS = 0.5
WEB_PROVIDERS = frozenset({"youtube", "soundcloud"})


def _refusal(response) -> str:
    """The reason code of a refused request, for the log. A message that is not
    a code stays out of it: it can quote a title or a path."""
    if response.status_code < 400:
        return ""
    body = json.loads(response.body)
    message = str(body.get("message"))
    return f" {message if re.fullmatch('[a-z]+(_[a-z]+)+', message) else body.get('error')}"


def _endpoint(deps: Deps, path: str, handler, *, owns_lock=False, waits=True, sends=False):
    """Run the sync handler in the threadpool, acquiring the app-wide lock
    unless it owns its lock sections. Return JSON payload or (status, payload).

    ``waits``: a write like any other, refused until an interrupted one is
    settled. ``sends``: it writes to Rekordbox and links what it wrote."""

    async def route(request):
        started = time.monotonic()
        response = await answer(request)
        elapsed = time.monotonic() - started
        # The usage record: which actions run, how long, how they end. The
        # route PATTERN only - never a name, a title or a path of the user's.
        refusal = _refusal(response)
        if request.method != "GET" or refusal or elapsed >= SLOW_REQUEST_SECONDS:
            log.info(
                "%s %s %d %d ms%s",
                request.method,
                path,
                response.status_code,
                elapsed * 1000,
                refusal,
            )
        return response

    async def answer(request):
        body = {}
        if request.method in ("POST", "PUT", "PATCH", "DELETE"):
            raw = await request.body()
            if raw:
                try:
                    body = json.loads(raw)
                except json.JSONDecodeError:
                    return JSONResponse(
                        {"error": "invalid_request", "message": "body must be JSON"},
                        status_code=400,
                    )
                if not isinstance(body, dict):
                    return JSONResponse(
                        {
                            "error": "invalid_request",
                            "message": "body must be a JSON object",
                        },
                        status_code=400,
                    )

        def work():
            event_id = request.path_params.get("event_id")
            # one rule for every action on an event, whatever is added later
            whole = event_id is not None and request.method != "GET" and handler is not events_delete
            preview = handler in (events_delete, events_tracks_remove) and body.get("dry_run", True)
            writes = waits and request.method not in ("GET", "HEAD") and not preview
            if owns_lock:
                if writes:
                    with deps.lock:
                        _require_recovered_links(deps)
                        if whole:
                            _require_whole_event(deps, event_id)
                return handler(deps, request, body)
            linking = sends and not preview
            with deps.lock:
                told = deps.recovery_result
                if writes:
                    _require_recovered_links(deps)
                if whole:
                    _require_whole_event(deps, event_id)
                try:
                    result = handler(deps, request, body)
                except Exception as exc:
                    # The collection commit may already be durable. Report
                    # the pending verification instead of inviting a replay:
                    # the message is the code of "nobody knows yet", never of
                    # "nothing was done".
                    if linking and link_recovery.pending(deps.conn):
                        log.warning("Interrupted %s (%s)", path, link_recovery.where(exc))
                        raise link_recovery.LinkRecoveryRequired("link_write_interrupted") from exc
                    raise
                # a later write makes an outcome told before it old news
                if linking and deps.recovery_result is told:
                    deps.recovery_result = None
                return result

        try:
            result = await run_in_threadpool(work)
        except Exception as exc:
            response = _error_response(exc)
            if type(exc) in (KeyError, TypeError, ValueError, provider_http.Unreachable):
                # a refusal, or a bug that looks like one: where it comes from
                log.info("%s %s: %s", request.method, path, link_recovery.where(exc))
            if response is None:
                # Raised, it would leave without CORS headers and the UI could
                # only report that the engine is down.
                log.exception("%s %s failed", request.method, path)
                response = JSONResponse(
                    {"error": "internal_error", "message": str(exc)}, status_code=500
                )
            return response
        if isinstance(result, FileResponse):
            return result
        if isinstance(result, tuple):
            status, payload = result
            return JSONResponse(payload, status_code=status)
        return JSONResponse(result)

    return route


class _Progress:
    """Real job progress on the canonical SSE bus (F16).

    pct always derives from done/total actual work units. Publishing happens
    from the worker thread back into the running loop via anyio.from_thread.
    """

    def __init__(self, bus: JobBus, kind: str):
        self._bus = bus
        self.job_id = uuidlib.uuid4().hex
        self.kind = kind
        self._start = time.monotonic()
        self._total = 0
        self._completed = 0

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        if exc_type is not None:
            # HTTP remains the error authority; never broadcast exception text.
            self.done(status="failed", status_code=getattr(exc, "status_code", None))

    def _publish(self, event_type: str, payload: dict) -> None:
        payload = {"job": self.job_id, "kind": self.kind, **payload}
        anyio.from_thread.run(self._bus.publish, event_type, payload)

    def publish(self, done: int, total: int) -> None:
        self._completed, self._total = done, total
        pct = round(100 * done / total) if total else 100
        self._publish("job.progress", {"done": done, "total": total, "pct": pct})

    def done(self, **summary) -> None:
        # No source names, paths, account identifiers or provider messages.
        log.info(
            "job=%s kind=%s status=%s completed=%d total=%d failed=%d skipped=%d "
            "elapsed_ms=%d provider_status=%s",
            self.job_id, self.kind, summary.get("status", "completed"),
            self._completed, self._total, summary.get("failed", 0),
            summary.get("not_attempted", 0), round(1000 * (time.monotonic() - self._start)),
            summary.get("status_code") or "-",
        )
        self._publish("job.done", summary)


def _require(body: dict, key: str):
    value = body.get(key)
    if value is None or value == "":
        raise ValueError(f"missing required field {key!r}")
    return value


def _require_list(body: dict, key: str) -> list:
    value = body.get(key)
    if not isinstance(value, list) or not value:
        raise ValueError(f"field {key!r} must be a non-empty list")
    return value


def _fingerprint_tuple(value):
    """JSON round-trip turns the mutate fingerprint tuples into lists; the
    freshness guard compares tuples, so convert back exactly."""
    if value is None:
        return None
    try:
        return tuple(tuple(part) for part in value)
    except TypeError:
        raise ValueError("fingerprint must be the value returned by the dry-run")


def _expanduser(value):
    # '~' must be expanded before any open() — sqlite/os don't expand it, so an
    # un-expanded '~/Library/.../master.db' fails with ENOENT at scan time even
    # though Settings validation (which DOES expanduser) showed a green tick.
    # Guard falsy so the empty/None "not configured yet" sentinel is preserved.
    return str(Path(value).expanduser()) if value else value


def _require_rekordbox(deps: Deps) -> None:
    if not deps.db_path or not deps.storage_root:
        raise ValueError(
            "configure rekordbox_db_path and storage_root in Settings first"
        )


def _require_storage(deps: Deps) -> None:
    if not deps.storage_root:
        raise ValueError("configure storage_root in Settings first")


def _get_source(deps: Deps, source_id: int) -> dict:
    source = repos.get_source(deps.conn, source_id)
    if source is None:
        raise KeyError(f"source {source_id} not found")
    return source


def _get_track(deps: Deps, track_id: int) -> dict:
    track = repos.get_track(deps.conn, track_id)
    if track is None:
        raise KeyError(f"library track {track_id} not found")
    return track


def _get_event(deps: Deps, event_id: int) -> dict:
    event = events_service.get_event(deps.conn, event_id)
    if event is None:
        raise KeyError(f"event {event_id} not found")
    return event


def _show_version(track: dict) -> bool:
    # Keep a manual choice visible after applying it. A completed event with
    # no manual choices still opens without reading the whole collection.
    return track["status"] == "matched" or (
        track["status"] == "applied" and bool(track.get("chosen_content_id"))
    )


def _matched_version(entry):
    return {key: entry.get(key) for key in ("title", "artist", "duration_ms")} if entry else None


def _event_track(track: dict, matches: dict) -> dict:
    """Event track payload + the adoption fields. ``adopted`` READS the 0010
    origin column (event-playlist-refresh) instead of the old inference "no
    Spotify id + a staged file", which was wrong for a hand-typed track that
    later claimed a file. 'matched' on top of adopted still means the dropped
    file duplicates a collection entry the user already owns, which is what
    the workspace tells them. Keep the requested metadata separate from the
    version actually linked to the track."""
    adopted = track.get("origin") == "adopted"
    duplicates = adopted and track["status"] == "matched"
    entry = matches.get(str(track.get("content_id"))) if _show_version(track) else None
    return {
        **track,
        # checked again on the way out: a database can come from an import
        "cover_url": provider_http.artwork_url(track.get("cover_url")),
        "review_identity": source_identity.review_identity(track, entry),
        "adopted": adopted,
        "duplicates_collection": duplicates,
        "duplicate_title": entry.get("title") if duplicates and entry else None,
        "duplicate_artist": entry.get("artist") if duplicates and entry else None,
        "matched_version": _matched_version(entry),
    }


def _matched_entries(deps, tracks: list[dict]) -> dict:
    """Resolve version labels and duplicate notices in one optional snapshot
    pass per event. An ambiguous row's best guess is not a match."""
    wanted = {
        str(track["content_id"])
        for track in tracks
        if track.get("content_id") and _show_version(track)
    }
    if not wanted:
        return {}
    try:
        rows = deps.cache().get(deps.storage_root)
    except Exception as exc:  # noqa: BLE001 - optional display metadata cannot block the event
        log.warning("Matched versions unavailable (%s)", type(exc).__name__)
        return {}
    return {
        str(row["content_id"]): row
        for row in rows
        if str(row.get("content_id")) in wanted
    }


def _event_tracks(deps, tracks: list[dict]) -> list[dict]:
    matches = _matched_entries(deps, tracks)
    _decorate_acquisition(deps, tracks)
    return [_event_track(track, matches) for track in tracks]


def _track_resolver(client):
    """Spotify metadata resolver for event track additions (11.1), on the
    shared spotify.resolve_track_meta ladder: without a session the add
    still succeeds with the anonymous oEmbed title instead of a 409."""

    def resolve(spotify_track_id: str):
        meta = resolve_track_meta([spotify_track_id], client).get(
            spotify_track_id
        )
        if meta is None:
            return None
        # library_service._spotify_track shape; duration/isrc are absent
        # from oEmbed results and stay nullable (add_track tolerates that).
        return {
            "spotify_track_id": spotify_track_id,
            "title": meta.get("title"),
            "artist": meta.get("artist"),
            "duration_ms": meta.get("duration_ms"),
            "isrc": meta.get("isrc"),
            "cover_url": meta.get("cover_url"),
        }

    return resolve


# --- sources (5.6) ----------------------------------------------------------------


def sources_list(deps, request, body):
    sources = repos.list_sources(deps.conn)
    for source in sources:
        source["cover_url"] = provider_http.artwork_url(source["cover_url"])
    return {"sources": sources}


def sources_add(deps, request, body):
    source = repos.add_source(
        deps.conn,
        _require(body, "spotify_playlist_id"),
        name=body.get("name", ""),
        tags=body.get("tags") or (),
        cover_url=body.get("cover_url") or None,
    )
    return 201, source


def sources_update(deps, request, body):
    source_id = request.path_params["source_id"]
    source = _get_source(deps, source_id)
    fields = {k: body[k] for k in _SOURCE_PATCHABLE if k in body}
    if not fields:
        raise ValueError(f"nothing to update; patchable fields: {_SOURCE_PATCHABLE}")
    if "name" in fields and not isinstance(fields["name"], str):
        raise ValueError("name must be a string")
    if "tags" in fields and (
        not isinstance(fields["tags"], list)
        or not all(isinstance(tag, str) for tag in fields["tags"])
    ):
        raise ValueError("tags must be a list of strings")
    with repos.transaction(deps.conn):
        if "tags" in fields:
            repos.retag_tracks(deps.conn, source_id, source["tags"], fields["tags"])
        updated = repos.update_source(deps.conn, source_id, **fields)
    deps.playlist_reads.pop(("source", source_id), None)
    return updated


def sources_remove(deps, request, body):
    source_id = request.path_params["source_id"]
    _get_source(deps, source_id)
    # 5.6: stop following ONLY - app-side cascade, Rekordbox rows and MyTags
    # are never touched (repos owns that contract).
    repos.remove_source(deps.conn, source_id)
    deps.playlist_reads.pop(("source", source_id), None)
    return {"removed": source_id}


def _sync_client(deps):
    if deps.spotify_client is None:
        raise NotConnectedError("no Spotify client configured")
    return deps.spotify_client


class _PlaylistSessionChanged(ConflictError):
    """The rest of this batch also belongs to an obsolete session."""


def _spotify_session(deps):
    return (
        getattr(deps.spotify_auth, "session_generation", 0),
        deps.settings.get("spotify_client_id"),
    )


def _playlist_guard(deps, targets=()):
    """Reserve each target under deps.lock before releasing it for Spotify.

    An overlapping read supersedes only its own targets. A disconnect,
    account change or database replacement invalidates the entire batch.
    """
    reads = deps.playlist_reads
    ticket = object()
    reads.update(dict.fromkeys(targets, ticket))
    conn, auth, client = deps.conn, deps.spotify_auth, deps.spotify_client

    def revision():
        return (
            deps.db_generation,
            _spotify_session(deps),
            deps.db_path,
            deps.storage_root,
        )

    original = revision()

    @contextmanager
    def guard(target=None):
        with deps.lock:
            # A different request can leave a pending commit while Spotify
            # is responding. A successful repair also invalidates this ticket.
            _require_recovered_links(deps)
            if (
                reads is not deps.playlist_reads
                or conn is not deps.conn
                or auth is not deps.spotify_auth
                or client is not deps.spotify_client
                or original != revision()
            ):
                raise _PlaylistSessionChanged(
                    "the account or database changed during this operation; run it again"
                )
            if target is not None and reads.get(target) is not ticket:
                raise ConflictError("the playlist read was superseded")
            yield

    return guard


# Between two requests of the cover fill. It shares the user's own Spotify limit:
# in a burst, a long history would use it up and their next sync be refused.
COVERS_PAUSE = 1.0


class _CoversStopped(Exception):
    """Unwind a paginated read without treating shutdown as a failed playlist."""


class _CoverClient:
    """Pace only background requests, including next pages and a retry after refresh."""

    def __init__(self, client, stopping, guard):
        self.client, self.stopping, self.guard = client, stopping, guard

    def _before_request(self):
        if self.stopping.is_set() or self.stopping.wait(COVERS_PAUSE):
            raise _CoversStopped
        # The account or database may have changed during the wait.
        with self.guard():
            if self.stopping.is_set():
                raise _CoversStopped

    def get(self, path):
        if isinstance(self.client, SpotifyClient):
            return self.client.get(path, retry=False, before_request=self._before_request)
        self._before_request()
        return self.client.get(path)


def fill_covers(deps) -> None:
    """Artwork for the tracks stored before Syncbox kept it. A playlist that did
    not change is never read in full again, so nothing else would bring it.
    Covers only: no track comes, goes or changes status.

    A playlist Spotify does not give is passed over, and so is a track it does
    not know (400, 404). Signed out, over the limit, offline or refused in any
    other way, the rest would fail too: the run ends and keeps what it has.

    ponytail: what Spotify has no picture for is asked for again at each run;
    keep the date of the last try if that gets long.
    """
    with deps.lock:
        if deps.spotify_auth is None or not deps.spotify_auth.connected():
            return
        conn = deps.conn
        guard = _playlist_guard(deps)
        client = _CoverClient(_sync_client(deps), deps.stopping, guard)
        playlists = [row[0] for row in conn.execute(
            "SELECT s.spotify_playlist_id FROM sources s JOIN library_tracks t ON t.source_id = s.id"
            " WHERE t.cover_url IS NULL AND t.status != 'removed_from_source'"
            " UNION SELECT e.spotify_playlist_id FROM events e JOIN event_tracks t ON t.event_id = e.id"
            " WHERE t.cover_url IS NULL AND t.origin = 'playlist'"
            " AND t.status NOT IN ('removed', 'removed_upstream')"
            " AND e.spotify_playlist_id NOT LIKE 'manual:%'"
        )]
    started = time.monotonic()
    read, unread, missing = set(), {}, []
    playlists_asked = tracks_asked = stored = 0
    try:
        for playlist_id in playlists:
            playlists_asked += 1
            try:
                fetched = library_service.fetch_playlist(client, playlist_id)
            except _PlaylistSessionChanged:
                raise
            except (ConflictError, SpotifyApiError) as exc:
                status = getattr(exc, "status_code", None)
                if status in (401, 429):
                    raise
                unread[playlist_id] = str(status or type(exc).__name__)
                continue
            read.update(t["spotify_track_id"] for t in fetched)
            with guard():
                stored += repos.store_covers(conn, {t["spotify_track_id"]: t["cover_url"] for t in fetched})
        # What no playlist just gave: streamed in Rekordbox, added to
        # an event by link, gone from its playlist, or in one that could not be read.
        with guard():
            missing = [row[0] for row in conn.execute(
                "SELECT spotify_track_id FROM event_tracks"
                " WHERE cover_url IS NULL AND spotify_track_id IS NOT NULL AND status != 'removed'"
                " UNION SELECT spotify_track_id FROM library_tracks"
                " WHERE cover_url IS NULL AND status = 'removed_from_source' AND content_id IS NOT NULL"
                " UNION SELECT t.spotify_track_id FROM library_tracks t JOIN sources s ON s.id = t.source_id"
                " WHERE t.cover_url IS NULL AND t.status != 'removed_from_source'"
                " AND s.spotify_playlist_id IN (SELECT value FROM json_each(?))"
                " UNION SELECT spotify_track_id FROM plays"
                " WHERE cover_url IS NULL AND spotify_track_id IS NOT NULL",
                (json.dumps(list(unread)),),
            ) if row[0] not in read]
        # In any order: what never gets a cover must not always come first, or a
        # run that is cut short would never reach the others.
        random.shuffle(missing)
        for ids in batched(missing, TRACKS_PER_REQUEST):
            tracks_asked += len(ids)
            for covers in iter_track_covers(client, ids):
                with guard():
                    stored += repos.store_covers(conn, covers)
    except _CoversStopped:
        return
    finally:
        if playlists or missing:
            log.info(
                "covers: %d stored, %d of %d playlists asked for (not read: %s), %d of %d tracks, %d ms",
                stored, playlists_asked, len(playlists), ", ".join(sorted(unread.values())) or "none",
                tracks_asked, len(missing), (time.monotonic() - started) * 1000,
            )


def start_filling_covers(deps) -> None:
    """Beside the app, which never waits for a picture nor stops for one. Called
    whenever covers can be missing: at startup, once Spotify is connected, after
    the database was replaced and after a sync if the last run was cut short. One
    at a time: a run that lost its session ends by itself, then the next begins."""
    deps.covers_cut_short = False

    def run():
        with deps.covers_lock:
            if deps.stopping.is_set():
                return
            try:
                fill_covers(deps)
            except (_PlaylistSessionChanged, NotConnectedError):
                deps.covers_cut_short = True
                log.info("covers: stopped, the account, the database or a folder changed")
            except Exception as exc:  # noqa: BLE001 - the drawings stay until the next run
                deps.covers_cut_short = True
                log.warning("covers: stopped early (%s, status %s, %s)", link_recovery.where(exc),
                            getattr(exc, "status_code", None), getattr(exc, "error_code", None))

    threading.Thread(target=run, name="syncbox-covers", daemon=True).start()


def _resume_covers(deps) -> None:
    """Spotify just answered: what a refusal or a lost network left can go on."""
    if deps.covers_cut_short:
        start_filling_covers(deps)


def _source_syncer(deps, sources):
    """Reserve the whole batch now, including playlists waiting their turn.
    Without the music folder, every track would be taken for missing: asked for
    again once Spotify has answered, a drive can leave meanwhile."""
    _require_paths(deps)
    conn, client = deps.conn, _sync_client(deps)
    guard = _playlist_guard(deps, (("source", source["id"]) for source in sources))

    def sync(source):
        key = ("source", source["id"])
        with guard(key):
            cache, root = deps.cache(), deps.storage_root
        return library_service.sync_one_source(
            conn, client, cache, root, source, lock=reachable(key)
        )

    @contextmanager
    def reachable(key):
        with guard(key):
            _require_paths(deps)
            yield

    return sync


def sources_sync_one(deps, request, body):
    with deps.lock:
        source = _get_source(deps, request.path_params["source_id"])
        sync = _source_syncer(deps, [source])
    with _Progress(deps.bus, "sources.sync") as progress:
        progress.publish(0, 1)
        result = sync(source)
        progress.publish(1, 1)
        progress.done(source_id=source["id"], **result["stats"])
        _resume_covers(deps)
        return result


def _sync_failure(exc, response):
    """Classify a source failure and, when needed, stop the remaining reads."""
    if response is None:
        status, details = 500, {"error": "internal_error"}
    else:
        status, details = response.status_code, json.loads(response.body)
    row = {
        "outcome": "failed",
        "error": details["error"],
        "status_code": details.get("status_code", status),
    }
    if isinstance(exc, SpotifyApiError):
        row["error"] = str(exc)
        if exc.error_code:
            row["error_code"] = exc.error_code
        if exc.error_code != "QUOTA_EXCEEDED" and exc.status_code != 401:
            return row, None
    elif isinstance(exc, ConflictError) and not isinstance(exc, _PlaylistSessionChanged):
        row["error"] = str(exc)
        return row, None
    return row, (status, details)


def sources_sync_all(deps, request, body):
    with deps.lock:
        sources = [s for s in repos.list_sources(deps.conn) if s["enabled"]]
        sync = _source_syncer(deps, sources)
    with _Progress(deps.bus, "sources.sync_all") as progress:
        results = []
        stop = None
        for done, source in enumerate(sources, start=1):
            if stop is not None:
                row = {"outcome": "not_attempted", "error": stop[1]["error"]}
            else:
                try:
                    row = sync(source)
                    row["outcome"] = "unchanged" if row["skipped"] else "changed"
                except Exception as exc:
                    response = _error_response(exc)
                    if response is None:
                        log.exception("playlist sync failed")
                    row, stop = _sync_failure(exc, response)
                    # its local number only: never a name nor Spotify's words
                    log.warning("playlist %d not read: %s", source["id"], row["status_code"])
            results.append({"source_id": source["id"], **row})
            progress.publish(done, len(sources))
        counts = {
            outcome: sum(row["outcome"] == outcome for row in results)
            for outcome in ("changed", "unchanged", "failed", "not_attempted")
        }
        synced = counts["changed"] + counts["unchanged"]
        status = "completed" if synced == len(sources) else "partial" if synced else "failed"
        summary = {"total": len(sources), "synced": synced, "status": status, **counts}
        progress.done(**summary)
        if synced:
            _resume_covers(deps)
        payload = {"results": results, "summary": summary}
        # Preserve the HTTP error contract when no source could be committed.
        if stop and not synced:
            status_code, details = stop
            return status_code, {**details, **payload}
        return payload


def _library_rows(deps, *, for_apply=False) -> list[dict]:
    """current_tags = what the Rekordbox entry carries, missing_tags = what it
    does not carry yet: that is the work left, the match alone says nothing
    about it."""
    tracks = repos.list_tracks(deps.conn)
    present = None
    if deps.db_path and deps.storage_root:
        try:
            present = {
                row["content_id"]: row
                for row in deps.cache().get(deps.storage_root)
                if matching.local_candidate(row)
            }
        except Exception:  # an unreadable collection must never hide the list
            if for_apply:
                raise
            log.warning("library list without Rekordbox tags", exc_info=True)
    for track in tracks:
        # checked again on the way out: a database can come from an import
        track["cover_url"] = provider_http.artwork_url(track["cover_url"])
        track["missing_tags"] = []
        track["current_tags"] = []
        linked = track["status"] in ("matched", "imported")
        entry = present.get(track["content_id"]) if linked and present is not None else None
        if not for_apply:
            track["review_identity"] = source_identity.review_identity(track, entry)
            track["matched_version"] = _matched_version(entry)
        if not linked:
            track["tag_status"] = "not_applicable"
        elif present is None:
            track["tag_status"] = "unavailable"
        elif entry is None:
            track["tag_status"] = "missing_link"
        else:
            track["tag_status"] = "checked"
            # Rekordbox can hold a tag without a name, or two of the same one
            tags = track["current_tags"] = sorted({n for n in entry["tags"] if n})
            track["missing_tags"] = [name for name in track["tags"] if name not in tags]
    return tracks


def library_tracks(deps, request, body):
    """Every followed track of every source, one request for the whole screen."""
    return {"tracks": _library_rows(deps)}


_REVIEWED = ("status", "content_id", "staging_file_path", "tags", "missing_tags")


def _reviewed_library_tracks(deps, body) -> dict[int, str | None]:
    """The tracks of the reviewed plan, if each would still get what was read.

    A link or a file that is gone since is not a change of plan: it can only
    leave the write, and apply_to_rekordbox reports it (staged-file-integrity).
    """
    review = body.get("review")
    planned = review.get("tracks") if isinstance(review, dict) else None
    if not isinstance(planned, list) or not planned:
        raise ValueError("review must hold the tracks that were shown")
    # A replacement collection can have the same size and mtime as the cached one.
    deps.cache().invalidate()
    now = {track["id"]: track for track in _library_rows(deps, for_apply=True)}
    identities = {}  # in the order of the plan
    for told in planned:
        # Python considers True equal to 1, but a boolean is not a track ID.
        if not isinstance(told, dict) or type(told.get("id")) is not int or told["id"] in identities:
            raise ValueError("each reviewed track needs its own id")
        track = now.get(told["id"])
        gone = track is not None and track["tag_status"] == "missing_link"
        if track is None or "review_identity" not in told or any(
            told.get(key) != track[key]
            for key in _REVIEWED
            if not (gone and key == "missing_tags")
        ):
            raise StaleSnapshotError("the tracks or their tags changed since review")
        identities[track["id"]] = told["review_identity"]
    return identities


def library_apply(deps, request, body):
    _require_paths(deps)
    identities = _reviewed_library_tracks(deps, body)
    with _Progress(deps.bus, "library.apply") as progress:
        progress.publish(0, 1)
        # ONE mutate() inside; ConflictError (wrong status / missing MyTag) -> 409.
        result = library_service.apply_to_rekordbox(
            deps.conn,
            deps.db_path,
            deps.backups_root,
            deps.cache(),
            deps.storage_root,
            list(identities),
            reviewed_identities=identities,
            retention=deps.retention,
            app_db_path=deps.app_db_path,
        )
        progress.publish(1, 1)
        progress.done(**result)
        log.info(
            "library apply: %d planned, %d written, %d not found any more",
            len(identities), result["imported"], len(result["reclassified_missing"]),
        )
        return result


# --- status (G1) --------------------------------------------------------------------


def status_get(deps, request, body):
    """G1: proactive read-only status - the title bar says that Rekordbox is
    open without waiting for a refused write. The UI polls it (interval +
    window focus + after any 423)."""
    connected = deps.spotify_auth is not None and deps.spotify_auth.connected()
    authorization = (
        deps.spotify_auth.authorization_status()
        if deps.spotify_auth is not None
        else {"pending": False, "result": None}
    )
    with deps.lock:
        recovery = _recovery_status(deps)
        paths = {key: deps.settings.get(key) for key in _PATH_SETTINGS}
    return {
        "rb_open": process_guard.is_rekordbox_running(),
        # configured, but gone since: an unplugged disk, a folder that moved
        "unavailable_paths": [
            key for key, path in paths.items() if path and _path_setting_error(key, path)
        ],
        **recovery,
        "spotify_connected": connected,
        "spotify_authorization_pending": authorization["pending"],
        "spotify_authorization_result": authorization["result"],
    }


# --- library tracks ----------------------------------------------------------------


_CANDIDATE_LIMIT = 10  # the interface shows a shortlist, not the collection


def _analysed(row) -> bool | None:
    """Did Rekordbox analyse this entry? None = it does not say.

    ponytail: any non-zero value counts. Rekordbox does not document the bits,
    read them apart if a partial analysis ever has to be told."""
    return None if row.get("analysed") is None else bool(row["analysed"])


def _collection_candidates(deps, track: dict, *, event: bool = False) -> list[dict]:
    """Shortlist local files for a manual choice. The library uses score order."""
    scored = matching.score_candidates(
        {
            "title": track["title"],
            "artist": track["artist"],
            "duration_ms": track["duration_ms"],
            "isrc": track["isrc"],
        },
        deps.cache().get(deps.storage_root),
    )
    if event:
        # A long edit can score zero due to its duration. Keep the linked file
        # and namesakes in the shortlist without changing automatic matching
        # or the score order within each group.
        title = matching.normalize(track["title"])
        artist = matching.normalize(track["artist"])
        current = track["content_id"] if track["status"] == "matched" else None

        def same_title_artist(row):
            return bool(
                title and artist
                and matching.normalize(row["title"]) == title
                and matching.normalize(row["artist"]) == artist
            )

        def priority(item):
            _, row = item
            if current is not None and str(row["content_id"]) == str(current):
                return 0
            return 1 if same_title_artist(row) else 2

        scored.sort(key=priority)
    return [
        {
            "content_id": row["content_id"],
            "title": row["title"],
            "artist": row["artist"],
            "duration_ms": row["duration_ms"],
            "bit_rate": row["bit_rate"],
            "confidence": confidence,
            "file_path": row.get("resolved_path") or row["file_path"],
            "format": Path(row["file_path"] or "").suffix[1:].upper(),
            "analysed": _analysed(row),
            **({"same_title_artist": same_title_artist(row)} if event else {}),
        }
        for confidence, row in scored[:_CANDIDATE_LIMIT]
    ]


def _require_known_content(deps, content_id: str) -> None:
    if not any(
        str(row["content_id"]) == content_id and matching.local_candidate(row)
        for row in deps.cache().get(deps.storage_root)
    ):
        raise KeyError(f"content {content_id} not found in the Rekordbox snapshot")


def track_candidates(deps, request, body):
    track = _get_track(deps, request.path_params["track_id"])
    _require_rekordbox(deps)
    return {"track_id": track["id"], "candidates": _collection_candidates(deps, track)}


def _chosen_content(deps, body) -> str | None:
    """The user's answer to "which version is it?": a collection entry, or
    null when none of them is the right one."""
    if "content_id" not in body:
        raise ValueError("missing required field 'content_id'")
    if body["content_id"] is None:
        return None
    _require_rekordbox(deps)
    content_id = str(body["content_id"])
    _require_known_content(deps, content_id)
    return content_id


def track_match_manual(deps, request, body):
    """G2 write half: the user picked a version, or said there is none (the
    row then joins the missing ones, 5.5). Same status guard as the automatic
    re-match (D22/5.6 transitions stay owned by their flows); confidence=100 -
    a user confirmation is authoritative."""
    track = _get_track(deps, request.path_params["track_id"])
    if track["status"] in _SETTLED:
        raise ConflictError(
            f"track {track['id']} is {track['status']!r}; manual match applies "
            "only to unresolved rows (restore/unignore first when applicable)"
        )
    content_id = _chosen_content(deps, body)
    found = content_id is not None
    deps.conn.execute(
        "UPDATE library_tracks SET status = ?, content_id = ?, match_method = ?, "
        "selected_local_path = NULL, selected_local_sha256 = NULL, staging_file_path = NULL, "
        "confidence = ?, updated_at = datetime('now') WHERE id = ?",
        (
            "matched" if found else "missing",
            content_id,
            "manual",  # a refusal too: the next sync must not undo it
            100 if found else None,
            track["id"],
        ),
    )
    return repos.get_track(deps.conn, track["id"])


def track_ignore(deps, request, body):
    track = _get_track(deps, request.path_params["track_id"])
    # D22 bookkeeping (prior_status stored exactly once) lives in repos.
    return repos.set_track_status(deps.conn, track["id"], "ignored")


def track_restore(deps, request, body):
    track = _get_track(deps, request.path_params["track_id"])
    # D22 unignore: back to the stored prior status, never 'new'.
    return repos.restore_track(deps.conn, track["id"])


def tracks_tag_delta(deps, request, body):
    """D16: bulk tag edits are ADD/REMOVE deltas on the pending app rows -
    never a union overwrite. (Rekordbox-side tagging happens at apply time
    through rb_write.apply_tag_delta with the same delta semantics.)"""
    track_ids = [int(t) for t in _require_list(body, "track_ids")]
    add = [str(t) for t in body.get("add") or []]
    remove = [str(t) for t in body.get("remove") or []]
    if not add and not remove:
        raise ValueError("provide at least one of 'add' or 'remove'")
    tracks = [_get_track(deps, track_id) for track_id in track_ids]
    conn = deps.conn
    conn.execute("BEGIN")
    try:
        for track in tracks:
            tags = [t for t in track["tags"] if t not in remove]
            tags += [t for t in add if t not in tags]
            conn.execute(
                "UPDATE library_tracks SET tags = ?, updated_at = datetime('now') "
                "WHERE id = ?",
                (json.dumps(tags), track["id"]),
            )
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    return {"tracks": [repos.get_track(conn, t["id"]) for t in tracks]}


# --- events (5.7, 11.1/11.2) --------------------------------------------------------


def events_list(deps, request, body):
    # Per-status counts: the event list is drawn from this one response,
    # without loading the tracks of events nobody opened.
    statuses = {}
    for row in deps.conn.execute(
        "SELECT event_id, status, COUNT(*) AS n FROM event_tracks "
        "GROUP BY event_id, status"
    ):
        statuses.setdefault(row["event_id"], {})[row["status"]] = row["n"]
    return {
        "events": [
            {
                # the plan of an interrupted deletion can be large: it is asked
                # for when the user goes back to it
                **{k: v for k, v in event.items() if k not in ("delete_plan", "delete_backup")},
                "counts": statuses.get(event["id"], {}),
            }
            for event in events_service.list_events(deps.conn)
        ]
    }


def events_create(deps, request, body):
    """5.7 modes: from a Spotify playlist / empty-manual. Playlist mode
    (owner-approved 2026-07-07) imports the playlist's tracks at creation —
    fetched BEFORE the event row is created so a Spotify failure (409/502)
    leaves no dead event behind. Same D20 mapper as the library sync."""
    name = _require(body, "name")
    held_on = events_service.event_day(body.get("held_on"))
    playlist_id = body.get("spotify_playlist_id")
    with deps.lock:
        # said before the playlist is read, and again under the final lock
        events_service.check_event_name(deps.conn, name)
        _require_storage(deps)
        conn = deps.conn
        client = _sync_client(deps) if playlist_id else None
        guard = _playlist_guard(deps)
    imported = library_service.fetch_playlist(client, playlist_id) if playlist_id else []
    with guard():
        event = None
        try:
            with repos.transaction(conn):
                event = events_service.create_event(
                    conn,
                    deps.storage_root,
                    name,
                    spotify_playlist_id=playlist_id,
                    manual=bool(body.get("manual")),
                    held_on=held_on,
                )
                for meta in imported:
                    events_service.add_track(
                        conn,
                        event,
                        spotify_track_id=meta["spotify_track_id"],
                        resolver=lambda tid, meta=meta: meta,
                        origin="playlist",
                    )
        except BaseException:
            if event is not None:
                # Only release newly claimed, still empty directories.
                directory = Path(event["staging_dir"])
                try:
                    (directory / "audio").rmdir()
                    directory.rmdir()
                except OSError:
                    log.warning("kept the staging directory after a failed event import")
            raise
        # A deleted event's integer ID can now belong to this new event.
        deps.playlist_reads.pop(("event", event["id"]), None)
        deps.playlist_reads.pop(("add", event["id"]), None)
        if imported:
            _try_match_event(deps, event)  # tracks land matched, not 'missing'
        return 201, {**event, "imported_tracks": len(imported)}


def events_get(deps, request, body):
    event = _get_event(deps, request.path_params["event_id"])
    tracks = events_service.list_event_tracks(deps.conn, event["id"])
    return {**event, "tracks": _event_tracks(deps, tracks)}


def events_update(deps, request, body):
    """The day and the pin are Syncbox's own and change at any time; the name
    is also a MyTag and a playlist, so it settles with the first apply."""
    event = _get_event(deps, request.path_params["event_id"])
    updates = {}
    if "name" in body:
        name = _require(body, "name")
        if event["status"] != "pending" or event.get("applied_at"):
            raise ConflictError(
                "an applied event cannot be renamed: its Rekordbox MyTag and "
                "smart playlist carry the current name"
            )
        name = events_service.check_event_name(deps.conn, name, event["id"])
        # Pending event: no Rekordbox footprint yet, so name and default_tag
        # (the future 'Situation' MyTag, 5.7) move together.
        updates |= {"name": name, "default_tag": name}
    if "held_on" in body:
        updates["held_on"] = events_service.event_day(body["held_on"])
    if "pinned" in body:
        if not isinstance(body["pinned"], bool):
            raise TypeError("pinned must be true or false")
        updates["pinned"] = int(body["pinned"])
    if not updates:
        raise ValueError("nothing to update: send name, held_on and/or pinned")
    deps.conn.execute(
        f"UPDATE events SET {', '.join(f'{column} = ?' for column in updates)} WHERE id = ?",
        (*updates.values(), event["id"]),
    )
    return events_service.get_event(deps.conn, event["id"])


def events_add_track(deps, request, body):
    spotify_track_id = body.get("spotify_track_id")
    with deps.lock:
        event = _get_event(deps, request.path_params["event_id"])
        guard = _playlist_guard(deps)
        key = ("add", event["id"])
        # Parallel additions share a ticket until the event ID is reused.
        ticket = deps.playlist_reads.setdefault(key, object())
        resolver = _track_resolver(deps.spotify_client)
    meta = resolver(spotify_track_id) if spotify_track_id else None
    with guard():
        if deps.playlist_reads.get(key) is not ticket or event != _get_event(deps, event["id"]):
            raise ConflictError("the event changed while resolving the track")
        track = events_service.add_track(
            deps.conn, event, spotify_track_id=spotify_track_id,
            resolver=lambda _: meta, title=body.get("title"), artist=body.get("artist"),
        )
        matched = _try_match_event(deps, event)
        if matched is not None:
            track = next((t for t in matched if t["id"] == track["id"]), track)
        return 201, _event_track(track, _matched_entries(deps, [track]))


def events_link_import_start(deps, request, body):
    row = link_imports.start(deps.conn, request.path_params["event_id"], body.get("url"), body.get("request_token"), choice=body.get("choice"))
    return 202, row


def events_link_import_list(deps, request, body):
    return {"imports": link_imports.list_imports(deps.conn, request.path_params["event_id"])}


def events_link_import_get(deps, request, body):
    event_id = request.path_params["event_id"]
    row = link_imports.get(deps.conn, event_id, request.path_params["import_id"])
    if row["manifest"]:
        tracks = events_service.list_event_tracks(deps.conn, event_id)
        identities = {}
        for track in tracks:
            key = (track["source_provider"], track["source_item_id"])
            if key not in identities or identities[key]["status"] in link_imports.INACTIVE:
                identities[key] = track
        seen = set()
        for entry in row["manifest"]["entries"]:
            key = (entry["provider"], entry["item_id"])
            track = identities.get(key)
            entry["existing_status"] = track["status"] if track else None
            entry["event_track_id"] = track["id"] if track else None
            entry["repeated"] = key in seen and entry["available"]
            seen.add(key)
    return row


def events_link_import_commit(deps, request, body):
    event_id = request.path_params["event_id"]
    result = link_imports.commit(deps.conn, event_id, request.path_params["import_id"], body.get("selected_keys"), readd_keys=body.get("readd_keys"))
    _try_match_event(deps, _get_event(deps, event_id))
    return result


def events_link_import_retry(deps, request, body):
    return link_imports.retry(deps.conn, request.path_params["event_id"], request.path_params["import_id"])


def events_link_import_dismiss(deps, request, body):
    return link_imports.dismiss(deps.conn, request.path_params["event_id"], request.path_params["import_id"])


def _require_whole_event(deps: Deps, event_id) -> None:
    """An event whose deletion was cut short can only be deleted: Rekordbox may
    have let go of its tracks already."""
    if _get_event(deps, event_id)["delete_phase"]:
        raise ConflictError("event_deletion_unfinished")


def _require_whole_event_of(deps: Deps, scope, row_id) -> None:
    """The same, for the screens that name a track and not its event."""
    row = scope == "event" and deps.conn.execute(
        "SELECT event_id FROM event_tracks WHERE id = ?", (row_id,)
    ).fetchone()
    if row:
        _require_whole_event(deps, row["event_id"])


def _get_event_track(deps: Deps, event: dict, track_id: int) -> dict:
    row = next(
        (
            track
            for track in events_service.list_event_tracks(deps.conn, event["id"])
            if track["id"] == track_id
        ),
        None,
    )
    if row is None:
        raise KeyError(f"event track {track_id} not found")
    return row


def events_track_remove(deps, request, body):
    """Owner-approved 2026-07-07: remove a NOT-YET-APPLIED track row from an
    event (a mispasted link must not stay 'missing' forever). App-DB only —
    an 'applied' row lives in Rekordbox and belongs to delete/reapply."""
    event = _get_event(deps, request.path_params["event_id"])
    track_id = request.path_params["track_id"]
    row = _get_event_track(deps, event, track_id)
    if events_service.settled_status(row) == "applied":  # gone from the playlist or not
        # (was 'imported' — a status the events vocabulary never produces,
        # so the guard was dead; found in owner testing 2026-07-07)
        raise ConflictError(
            "an applied track is in Rekordbox; the event delete/reapply "
            "flows own that transition"
        )
    if row["staging_file_path"] or row["origin"] == "playlist":
        # The next reading of the playlist would add it right back: a refusal
        # has to outlive it. The same goes for a file: the row holds a file of the event's folder (dropped there, or
        # downloaded): deleting it would leave that file unreferenced and the
        # next claim would adopt it right back. 'ignored' is inert (never
        # matched, claimed, applied nor counted) and the RETAINED staged path
        # is what makes the removal stick.
        deps.conn.execute(
            "UPDATE event_tracks SET status = 'ignored', "
            "updated_at = datetime('now') WHERE id = ?",
            (track_id,),
        )
        return {"removed": track_id}
    deps.conn.execute("DELETE FROM event_tracks WHERE id = ?", (track_id,))
    return {"removed": track_id}


def _other_requests(conn, track):
    """Read-only context for a version choice, never a matching rule.

    Compare provider IDs first. Two manual requests without IDs can share
    the same written title, artist and duration without proving file identity.
    """
    if track["source_provider"] and track["source_item_id"]:
        predicate = "t.source_provider = ? AND t.source_item_id = ?"
        values = (track["source_provider"], track["source_item_id"])
    elif track["spotify_track_id"]:
        predicate = "t.spotify_track_id = ?"
        values = (track["spotify_track_id"],)
    elif track["title"] and track["artist"] and track["duration_ms"]:
        predicate = (
            "t.source_item_id IS NULL AND t.spotify_track_id IS NULL "
            "AND t.title = ? AND t.artist = ? AND t.duration_ms = ?"
        )
        values = (track["title"], track["artist"], track["duration_ms"])
    else:
        return []
    return [
        dict(row)
        for row in conn.execute(
            "SELECT e.name, (SELECT count(*) FROM event_tracks p "
            "WHERE p.event_id = t.event_id AND p.id <= t.id "
            "AND p.status NOT IN ('removed', 'ignored', 'removed_upstream')) AS position "
            "FROM event_tracks t JOIN events e ON e.id = t.event_id "
            "WHERE t.event_id != ? AND t.status NOT IN ('removed', 'ignored', 'removed_upstream') "
            f"AND {predicate} ORDER BY e.id, t.id",
            (track["event_id"], *values),
        )
    ]


def events_track_candidates(deps, request, body):
    event = _get_event(deps, request.path_params["event_id"])
    track = _get_event_track(deps, event, request.path_params["track_id"])
    _require_rekordbox(deps)
    return {
        "track_id": track["id"],
        "candidates": _collection_candidates(deps, track, event=True),
        "other_requests": _other_requests(deps.conn, track),
    }


def events_track_facts(deps, request, body):
    """What can be checked right now about one track, each fact on its own:
    is its file there, is it still in Rekordbox, analysed there, and does its
    entry carry the tag of the event. None = could not be checked, and is shown
    as such.

    Asked for one track at a time, when its panel opens: the list itself must
    not need the whole collection."""
    event = _get_event(deps, request.path_params["event_id"])
    track = _get_event_track(deps, event, request.path_params["track_id"])
    facts = {"file": None, "entry": None, "analysed": None, "tagged": None, "version": None}
    linked = track["content_id"] and events_service.settled_status(track) in ("matched", "applied")
    if not linked:
        if track["staging_file_path"]:
            facts["file"] = staged_file_ok(track["staging_file_path"])
        return facts
    try:
        rows = deps.cache().get(deps.storage_root)
    except Exception as exc:  # noqa: BLE001 - unknown is an answer here
        log.warning("Track facts unavailable (%s)", type(exc).__name__)
        return facts
    entry = next((r for r in rows if str(r["content_id"]) == str(track["content_id"])), None)
    if entry is None:
        return {**facts, "entry": False}  # deleted in Rekordbox since
    return {
        "entry": True,
        "file": _duplicate_file_available(entry, deps.storage_root),
        "analysed": _analysed(entry),
        "tagged": event["default_tag"] in entry["tags"],
        "version": {key: entry[key] for key in ("title", "artist", "duration_ms")},
    }


def events_track_match(deps, request, body):
    """The user says which collection entry an event track is; a null
    content_id means none of them, and the track goes back to missing."""
    event = _get_event(deps, request.path_params["event_id"])
    track = _get_event_track(deps, event, request.path_params["track_id"])
    events_service.choose_match(deps.conn, track, _chosen_content(deps, body))
    return _event_tracks(deps, [_get_event_track(deps, event, track["id"])])[0]


def events_track_restore(deps, request, body):
    """Undo a rejection (5.7 'A rejection can be undone'): the row goes back
    to 'missing' and through the SAME match-then-claim tail as events_claim,
    so its state is RE-DERIVED from the collection and from the file as they
    stand NOW - matching an entry or claiming its file exactly as a freshly
    adopted row would.

    Deliberately NOT the D22 library restore-to-prior_status (owner decision
    2026-08-21): an adopted row's correctness depends on its file still being
    there, so a track restored after its staged file vanished must come back
    'missing', never a stale 'ready'. Re-deriving is self-healing; a stored
    prior status is a lie waiting to happen. The staged path is kept - it is
    still this row's file, and keeping it referenced keeps re-adoption out.
    """
    event = _get_event(deps, request.path_params["event_id"])
    track_id = request.path_params["track_id"]
    row = _get_event_track(deps, event, track_id)
    if row["status"] != "ignored":
        raise ConflictError(
            "only a rejected track can be restored; this one is "
            f"'{row['status']}'"
        )
    deps.conn.execute(
        "UPDATE event_tracks SET status = 'missing', "
        "updated_at = datetime('now') WHERE id = ?",
        (track_id,),
    )
    _try_match_event(deps, event)  # best-effort, as everywhere else
    events_service.claim_staged_files(deps.conn, event)
    return _event_tracks(deps, [_get_event_track(deps, event, track_id)])[0]


def events_track_keep(deps, request, body):
    """Dismiss a departure signal (event-playlist-refresh): the row goes back
    to the status it held before the refresh and becomes 'manual'.

    The origin flip is the whole point: a track the user deliberately keeps
    despite its absence from the playlist IS a manual track from now on, so
    the NEXT refresh skips it by the existing origin rule instead of
    re-signalling it. No second flag, no new exclusion list.
    """
    event = _get_event(deps, request.path_params["event_id"])
    track_id = request.path_params["track_id"]
    row = _get_event_track(deps, event, track_id)
    if row["status"] != "removed_upstream":
        raise ConflictError(
            "only a track that left the playlist can be kept; this one is "
            f"'{row['status']}'"
        )
    deps.conn.execute(
        "UPDATE event_tracks SET status = ?, prior_status = NULL, "
        "origin = 'manual', updated_at = datetime('now') WHERE id = ?",
        (row["prior_status"] or "missing", track_id),
    )
    return _event_tracks(deps, [_get_event_track(deps, event, track_id)])[0]


def events_refresh(deps, request, body):
    """Re-read the event's Spotify playlist and reconcile it (5.7 +
    event-playlist-refresh): {added, updated, removed, changes, set_aside}.

    NO _require_rekordbox and no mutate(): the whole thing reads Spotify and
    writes the app DB, so it stays available with Rekordbox open. Imported
    rows go through the same best-effort _try_match_event as every other
    event mutation, so they land matched rather than 'missing'.
    """
    with deps.lock:
        event = _get_event(deps, request.path_params["event_id"])
        if str(event["spotify_playlist_id"] or "").startswith("manual:"):
            raise ConflictError(
                "this event has no Spotify playlist: add its tracks by link or "
                "by hand, there is nothing to refresh from"
            )
        conn, client = deps.conn, _sync_client(deps)
        key = ("event", event["id"])
        guard = _playlist_guard(deps, [key])
    fetched = library_service.fetch_playlist(client, event["spotify_playlist_id"])
    with guard(key):
        if event != _get_event(deps, event["id"]) or event["delete_phase"]:
            raise ConflictError("the event changed while refreshing; run it again")
        with repos.transaction(conn):
            result = events_service.refresh_from_playlist(conn, event, fetched)
        if result["added"]:
            _try_match_event(deps, event)
        return result


def events_match(deps, request, body):
    event = _get_event(deps, request.path_params["event_id"])
    _require_paths(deps)
    tracks = events_service.match_event_tracks(
        deps.conn, event, deps.cache(), deps.storage_root
    )
    return {"tracks": _event_tracks(deps, tracks)}


def _try_match_event(deps, event):
    """Matching is 100% automatic (owner decision 2026-07-07, no button):
    run on every event mutation that can leave a 'missing'/'ambiguous' row —
    add, playlist import, claim — and (client-side) when the event opens or
    Rekordbox closes. Reads the cached snapshot only, so it runs with
    Rekordbox open too. Best-effort BY DESIGN: the mutation already
    succeeded; a matcher failure (Rekordbox not configured yet, drive
    unplugged, snapshot error) leaves the rows as they are, re-attempted on
    the next trigger."""
    try:
        _require_paths(deps)
        return events_service.match_event_tracks(
            deps.conn, event, deps.cache(), deps.storage_root
        )
    except Exception:
        log.warning("automatic matching failed", exc_info=True)
        return None


def events_claim(deps, request, body):
    """claim -> adopt -> match -> claim (event-staged-file-adoption).

    The FIRST claim runs before adoption so a dropped file that satisfies a
    track already waiting for it is consumed by that track instead of being
    adopted as a near-duplicate; matching then gives every adopted row its
    chance to land on the collection entry the user already owns, and the
    trailing claim readies what matched nothing. No _require_rekordbox and
    no mutate(): all four steps read the snapshot and write the app DB, so
    the whole thing runs with Rekordbox open.
    """
    event = _get_event(deps, request.path_params["event_id"])
    found = events_service.claim_staged_files(deps.conn, event)
    found += events_service.adopt_staged_files(deps.conn, event)
    _try_match_event(deps, event)  # any still-missing row re-matches too
    found += events_service.claim_staged_files(deps.conn, event)
    # as they stand now: an adopted file may have matched an entry already owned
    ids = {track["id"] for track in found}
    claimed = [
        track
        for track in events_service.list_event_tracks(deps.conn, event["id"])
        if track["id"] in ids
    ]
    return {"claimed": _event_tracks(deps, claimed)}


def _collection_or_none(deps: Deps):
    try:
        return deps.cache().get(deps.storage_root)
    except Exception as exc:  # noqa: BLE001 - the answer is then the cautious one
        log.warning("Collection unavailable for the event folder (%s)", type(exc).__name__)
        return None


def events_unlisted(deps, request, body):
    """The files of the event folder no track uses. A read, apart from claim:
    it is asked after each action, and must neither match nor adopt."""
    event = _get_event(deps, request.path_params["event_id"])
    paths = events_service.unlisted_files(
        deps.conn, event, deps.storage_root, _collection_or_none(deps)
    )
    return {"unlisted": [{"path": path, "mark": events_service.file_mark(path)} for path in paths]}


def events_unlisted_trash(deps, request, body):
    """Send the files shown to the user to the Trash. Rekordbox is only read."""
    event = _get_event(deps, request.path_params["event_id"])
    try:
        files = {str(one["path"]): one["mark"] for one in _require_list(body, "files")}
    except (KeyError, TypeError) as exc:
        raise ValueError("files must be the ones shown, each with its mark") from exc
    _require_mounted_storage(deps)
    return events_service.trash_unlisted(
        deps.conn, event, deps.storage_root, _collection_or_none(deps), files,
        consent=bool(body.get("consent_to_permanent_delete")),
    )


def _require_mounted_storage(deps: Deps) -> None:
    """An unplugged drive says nothing about the tracks: stop before any of
    them is taken for missing, or their files for gone."""
    _require_storage(deps)
    if _path_setting_error("storage_root", deps.storage_root):
        raise ConflictError("storage_unavailable")


def _require_paths(deps: Deps) -> None:
    _require_rekordbox(deps)
    _require_mounted_storage(deps)
    if _path_setting_error("rekordbox_db_path", deps.db_path):
        raise ConflictError("database_unavailable")


def _require_collection(deps: Deps) -> None:
    """To settle an interrupted write, only the collection has to be there. A
    music folder lost for good must not close the only way out: its files are
    shown as missing. The code differs: nothing is said of what was written."""
    _require_rekordbox(deps)
    if _path_setting_error("rekordbox_db_path", deps.db_path):
        raise ConflictError("link_collection_unavailable")


def _events_apply(deps, request, body, *, only_delta: bool):
    event = _get_event(deps, request.path_params["event_id"])
    _require_paths(deps)
    # The route holds deps.lock through apply_event. Check every reviewed track,
    # including a changed recording or staged file at the same track ID. One that
    # got ready since, a download that ended, waits for the next send.
    current = {key: event[key] for key in ("name", "default_tag", "created_at")}
    review = body.get("review")
    tracks = review.get("tracks") if isinstance(review, dict) else None
    if not isinstance(tracks, list) or any(
        not isinstance(t, dict) or type(t.get("id")) is not int or "review_identity" not in t
        for t in tracks
    ):
        raise StaleSnapshotError("Missing or invalid event review.")
    # Check the ordered rows here and their recordings on the snapshot used for the write.
    identities = {t["id"]: t["review_identity"] for t in tracks}
    review = {
        **review,
        "tracks": [{k: v for k, v in t.items() if k != "review_identity"} for t in tracks],
    }
    current["tracks"] = [
        dict(row)
        for row in deps.conn.execute(
            "SELECT id, status, content_id, staging_file_path FROM event_tracks "
            "WHERE event_id = ? AND status IN ('matched', 'ready') ORDER BY id",
            (event["id"],),
        )
        if row["id"] in identities
    ]
    if review != current:
        raise StaleSnapshotError("the event or its tracks changed since review")
    if identities:
        deps.cache().invalidate()  # Read the linked recordings again even if the DB timestamp survived.
    with _Progress(deps.bus, "events.reapply" if only_delta else "events.apply") as progress:
        progress.publish(0, 1)
        result = events_service.apply_event(
            deps.conn,
            deps.db_path,
            deps.backups_root,
            deps.cache(),
            deps.storage_root,
            event,
            track_ids=list(identities),
            reviewed_identities=identities,
            only_delta=only_delta,
            retention=deps.retention,
            app_db_path=deps.app_db_path,
        )
        progress.publish(1, 1)
        progress.done(event_id=event["id"], **{k: result[k] for k in ("noop", "applied")})
        log.info("event %d sent: %d tracks written", event["id"], result["applied"])
        return result


def events_apply(deps, request, body):
    return _events_apply(deps, request, body, only_delta=False)


def events_reapply(deps, request, body):
    # 11.2: the same 5.7 apply pipeline restricted to the delta.
    return _events_apply(deps, request, body, only_delta=True)


def events_tracks_remove(deps, request, body):
    """Preview by default; execution must echo the complete displayed plan.

    The Rekordbox guard is conditional (event-track-removal): a batch whose
    entries were never applied has no Rekordbox footprint at all, so it must
    not demand a configured/closed Rekordbox for nothing. Closed-ness itself
    is enforced where every other write enforces it - inside mutate().
    """
    event = _get_event(deps, request.path_params["event_id"])
    track_ids = _require_list(body, "track_ids")
    _require_mounted_storage(deps)
    tracks = events_service.list_event_tracks(deps.conn, event["id"])
    if event_remove.needs_rekordbox(tracks, track_ids):
        _require_paths(deps)
    return event_remove.remove_tracks(
        deps.conn,
        deps.db_path,
        deps.backups_root,
        deps.cache(),
        deps.storage_root,
        event,
        track_ids=track_ids,
        dry_run=bool(body.get("dry_run", True)),
        plan=body.get("plan"),
        consent_to_permanent_delete=bool(body.get("consent_to_permanent_delete")),
        retention=deps.retention,
        app_db_path=deps.app_db_path,
    )


def events_delete(deps, request, body):
    """Preview by default; execution must echo the complete displayed plan."""
    event = _get_event(deps, request.path_params["event_id"])
    _require_paths(deps)
    return events_service.delete_event(
        deps.conn,
        deps.db_path,
        deps.backups_root,
        deps.cache(),
        deps.storage_root,
        event,
        dry_run=bool(body.get("dry_run", True)),
        plan=body.get("plan"),
        consent_to_permanent_delete=bool(body.get("consent_to_permanent_delete")),
        retention=deps.retention,
        app_db_path=deps.app_db_path,
    )


# --- missing tracks (5.5) -----------------------------------------------------------


def missing_list(deps, request, body):
    scope = request.path_params["scope"]
    with deps.lock:
        if scope == "collection":
            _require_rekordbox(deps)
        root = deps.storage_root or None
        entries = missing_service.list_missing(
            deps.conn, scope, cache=deps.cache() if deps.db_path else None, storage_root=root
        )
        _decorate_acquisition(deps, entries)
    # hundreds of files to open: the rest of the app does not wait for it
    return {"scope": scope, "entries": missing_service.add_leads(entries, root)}


def _local_audio(body, *, instead_of: str | None = None) -> Path:
    """An audio file Syncbox can import, or one of the kind Rekordbox already
    has for this entry: a moved .aac is still the file of its entry."""
    path = _body_path(body, must_exist=True).resolve()
    known = {*FILE_TYPE_BY_EXT, Path(instead_of or "").suffix.lower()} - {""}
    if path.suffix.lower() not in known or not audio_metadata(path):
        raise ValueError("invalid_local_audio_file")
    return path


def missing_status(deps, request, body):
    scope, row_id = request.path_params["scope"], request.path_params["row_id"]
    _require_whole_event_of(deps, scope, row_id)
    status = _require(body, "status")
    if status != "relinked":
        return missing_service.set_missing_status(deps.conn, scope, row_id, status)
    path = _local_audio(body)
    return missing_service.set_missing_status(
        deps.conn, scope, row_id, status, path=path, sha256=_file_sha256(path)
    )


def _missing_row(deps, content_id: str) -> dict:
    row = next(
        (r for r in deps.cache().get(deps.storage_root) if r["content_id"] == content_id),
        None,
    )
    if row is None:
        raise KeyError(f"content {content_id} not found in the Rekordbox snapshot")
    if not row["file_missing"]:
        raise ConflictError("file_is_back")
    return row


def _lost_row(deps, content_id: str) -> dict:
    """The entry, once sure that its file is lost and not only out of reach."""
    row = _missing_row(deps, content_id)
    out = missing_service.unreachable(row, deps.storage_root)
    if out:
        raise ConflictError(out["reason"])
    return row


def missing_remove(deps, request, body):
    """G3: 'remove' a missing collection entry = SOFT-DELETE through mutate
    (423-guarded, backup, reversible). Never touches audio files."""
    _require_paths(deps)
    content_id = str(request.path_params["content_id"])
    cache = deps.cache()
    _lost_row(deps, content_id)
    with mutate(
        deps.db_path,
        deps.backups_root,
        retention=deps.retention,
        expected_fingerprint=cache.current_fingerprint,
        open_db=open_rekordbox,
        invalidate_cache=cache.invalidate,
        app_db_path=deps.app_db_path,
        backup_reason="missing_remove",
    ) as db:
        soft_delete_content(db, content_id)
    return {"soft_deleted": content_id}


def missing_relink(deps, request, body):
    _require_paths(deps)
    # before the consent: nobody agrees to what is then refused. A file out of
    # reach can be replaced, for a drive that is gone for good.
    row = _missing_row(deps, str(request.path_params["content_id"]))
    path = _local_audio(body, instead_of=row["file_path"])
    stored = missing_service.relink_collection_file(
        deps.db_path,
        deps.backups_root,
        deps.cache(),
        deps.storage_root,
        request.path_params["content_id"],
        path,
        anlz_consent=bool(body.get("anlz_consent")),
        retention=deps.retention,
        app_db_path=deps.app_db_path,
    )
    return {"content_id": request.path_params["content_id"], "stored_path": stored}


# --- optional Deezer acquisition (B1) -----------------------------------------------


def _has_deezer_arl(deps) -> bool:
    return bool(deps.secrets and deps.secrets.get(acquisition.DEEZER_ARL_SECRET))


def _decorate_acquisition(deps, entries: list[dict]) -> None:
    enabled = bool(deps.settings.get("deezer_acquisition_enabled"))
    has_arl = _has_deezer_arl(deps)
    component = acquisition.component_status(deps.data_dir)
    ready = enabled and has_arl and bool(component.get("installed"))
    for entry in entries:
        if entry.get("unreachable"):  # the file may well be there: nothing to replace
            entry["acquisition"] = {
                "provider": "deezer", "available": False, "reason": entry["unreachable"]["reason"]}
            continue
        reason = None
        provider = entry.get("source_provider") if source_identity.exact_source(entry) else "deezer"
        if provider in WEB_PROVIDERS:
            web_enabled = deps.settings.get("web_audio_enabled")
            web_status = web_audio.component_status(deps.data_dir)
            installed = web_status["installed"]
            entry["acquisition"] = {"provider": provider, "available": web_enabled and installed,
                                    "reason": None if web_enabled and installed else (web_status.get("reason") or "web_audio_component_missing") if web_enabled else "web_audio_component_disabled"}
            continue
        if not enabled:
            reason = "disabled"
        elif not has_arl:
            reason = "missing_arl"
        elif not component.get("installed"):
            reason = "component_not_installed"
        elif source_identity.exact_source(entry) and "exact_deezer_item" not in component.get("capabilities", []):
            reason = "deezer_component_upgrade_required"
        elif not source_identity.exact_source(entry) and not entry.get("isrc"):
            reason = "missing_isrc"
        entry["acquisition"] = {
            "provider": "deezer",
            "available": ready and reason is None,
            "reason": reason,
        }


def acquisition_status(deps, request, body):
    return {
        "provider": "deezer",
        "enabled": bool(deps.settings.get("deezer_acquisition_enabled")),
        "has_arl": _has_deezer_arl(deps),
        "component": acquisition.component_status(deps.data_dir),
        "web_audio": {"enabled": deps.settings.get("web_audio_enabled"), "component": web_audio.component_status(deps.data_dir)},
    }


def acquisition_arl_set(deps, request, body):
    if deps.secrets is None:
        raise ValueError("secrets store is not configured")
    deps.secrets.set(
        acquisition.DEEZER_ARL_SECRET, acquisition.validate_arl(_require(body, "arl"))
    )
    return acquisition_status(deps, request, body)


def acquisition_arl_delete(deps, request, body):
    if deps.secrets is not None:
        deps.secrets.delete(acquisition.DEEZER_ARL_SECRET)
    return acquisition_status(deps, request, body)


def acquisition_deezer_search(deps, request, body):
    """Manual-search panel backend: public Deezer catalogue, no credentials."""
    with deps.lock:
        if not deps.settings.get("deezer_acquisition_enabled"):
            raise ValueError("deezer_disabled")
    query = (request.query_params.get("q") or "").strip()
    if not query:
        raise ValueError("missing required query parameter 'q'")
    return {"results": acquisition.deezer_search(query)}


def acquisition_component_install(deps, request, body):
    with deps.lock:
        if not deps.settings.get("deezer_acquisition_enabled"):
            raise ValueError("enable Deezer acquisition before installing the component")
    with deps.install_lock:
        return {"component": deps.acquisition_installer(deps.data_dir)}


def acquisition_web_component_install(deps, request, body):
    @contextmanager
    def idle():
        """Nothing may be running the version that goes away."""
        with deps.lock:
            _require_idle_web_audio(deps)
            yield

    with idle():
        pass  # said at once, not after the download
    with deps.install_lock:
        return web_audio.install_component(deps.data_dir, swapping=idle)


def _require_idle_web_audio(deps):
    if not deps.settings.get("web_audio_enabled"):
        raise LinkError("web_audio_component_disabled")
    if deps.conn.execute("SELECT 1 FROM acquisition_jobs WHERE provider IN ('youtube', 'soundcloud') AND status = 'running'").fetchone() or deps.conn.execute("SELECT 1 FROM event_link_imports WHERE source_provider IN ('youtube', 'soundcloud') AND state = 'resolving'").fetchone():
        raise ConflictError("web_audio_busy")


def _acquisition_entry(
    deps, scope: str, ref: str, *, require_isrc: bool = True, conn=None, published_output=None
) -> dict:
    # require_isrc=False: a manually chosen Deezer track supplies its own
    # ISRC, so the row does not need one
    conn = deps.conn if conn is None else conn

    def isrc_of(value) -> str | None:
        return acquisition.normalize_isrc(value) if require_isrc else None

    if scope in ("library", "event"):
        if scope == "event":
            row = conn.execute(
                "SELECT event_tracks.*, events.staging_dir, events.slug AS event_slug, "
                "events.delete_phase AS event_delete_phase "
                "FROM event_tracks JOIN events ON events.id = event_tracks.event_id "
                "WHERE event_tracks.id = ?",
                (ref,),
            ).fetchone()
        else:
            row = conn.execute(
                "SELECT * FROM library_tracks WHERE id = ?", (ref,)
            ).fetchone()
        if row is None:
            raise KeyError(f"{scope} track {ref} not found")
        recovered_owner = published_output and row["status"] in {"ready", "applied", "imported"} and row["staging_file_path"] == published_output
        if row["status"] not in missing_service.MISSING_STATUSES and not recovered_owner:
            raise ConflictError(f"{scope} track {ref} is not missing")
        if scope == "event" and row["event_delete_phase"]:
            raise ConflictError(
                "the event is being deleted and cannot accept downloads"
            )
        entry = {
            "scope": scope,
            # Canonical ref: always the id SQLite actually resolved, so
            # spellings such as '01' can never coexist with '1' as two
            # distinct active keys.
            "ref": str(row["id"]),
            "status": row["status"],
            "title": row["title"],
            "artist": row["artist"],
            "isrc": row["isrc"] if scope == "event" and source_identity.exact_source(dict(row)) else isrc_of(row["isrc"]),
            "provider": row["source_provider"] if scope == "event" and source_identity.exact_source(dict(row)) else "deezer",
            "source_item_id": row["source_item_id"] if scope == "event" and source_identity.exact_source(dict(row)) else None,
            "source_url": row["source_url"] if scope == "event" and source_identity.exact_source(dict(row)) else None,
            "event_id": row["event_id"] if scope == "event" else None,
            "event_track_id": row["id"] if scope == "event" else None,
            "library_track_id": row["id"] if scope == "library" else None,
        }
        if scope == "event":
            staging_dir = row["staging_dir"] or str(
                Path(deps.storage_root) / SYNC_DIR_NAME / "events" / row["event_slug"]
            )
            destination_dir = acquisition.event_audio_destination(
                deps.storage_root, staging_dir, event_slug=row["event_slug"]
            )
            if not row["staging_dir"]:
                conn.execute(
                    "UPDATE events SET staging_dir = ? WHERE id = ?",
                    (str(destination_dir.parent), row["event_id"]),
                )
            entry["destination_dir"] = str(destination_dir)
        else:
            entry["destination_dir"] = str(
                acquisition.collection_destination(deps.storage_root)
            )
        return entry
    if scope == "collection":
        # it can end in Rekordbox (relink), and it writes in the music folder
        _require_paths(deps)
        row = _lost_row(deps, str(ref))
        return {
            "scope": scope,
            "ref": str(row["content_id"]),
            "title": row["title"],
            "artist": row["artist"],
            "isrc": isrc_of(row["isrc"]),
            "event_id": None,
            "event_track_id": None,
            "library_track_id": None,
            "destination_dir": str(
                acquisition.collection_destination(deps.storage_root)
            ),
        }
    raise ValueError(f"unknown acquisition scope {scope!r}")


def _job_row(conn, job_id: int) -> dict:
    row = conn.execute(
        "SELECT * FROM acquisition_jobs WHERE id = ?", (job_id,)
    ).fetchone()
    if row is None:
        raise KeyError(f"acquisition job {job_id} not found")
    return dict(row)


_JOB_TRANSITIONS = {
    "queued": frozenset({"running", "failed"}),
    "running": frozenset(
        {"downloaded", "relinked", "relink_blocked", "relink_failed", "failed"}
    ),
}


def _update_job(conn, job_id: int, **values) -> dict:
    current = _job_row(conn, job_id)
    next_status = values.get("status")
    if next_status is not None and next_status != current["status"]:
        allowed = _JOB_TRANSITIONS.get(current["status"], frozenset())
        if next_status not in allowed:
            raise ValueError(
                f"invalid acquisition job transition "
                f"{current['status']!r} -> {next_status!r}"
            )
    assignments = ", ".join(f"{key} = ?" for key in values)
    conn.execute(
        f"UPDATE acquisition_jobs SET {assignments}, updated_at = datetime('now') WHERE id = ?",
        (*values.values(), job_id),
    )
    return _job_row(conn, job_id)


def acquisition_job_get(deps, request, body):
    return _job_row(deps.conn, request.path_params["job_id"])


def _acquisition_error_text(exc: Exception) -> str:
    """Persist the actual failure reason, not just the exception class name."""
    return (str(exc).strip() or type(exc).__name__)[:300]


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _published_output(job: dict) -> str | None:
    """Validated resume point: this job's durably published output, or None.

    A job that crossed the ``publishing``/``published`` phase persisted its
    deterministic destination and content hash BEFORE moving the file, so a
    restart can finish the owner update or relink from the existing output
    instead of downloading again (and drifting to a `` - 2`` duplicate).
    """
    if job.get("phase") not in ("publishing", "published"):
        return None
    path = job.get("published_path")
    digest = job.get("published_sha256")
    if not path or not digest:
        return None
    candidate = Path(path)
    if candidate.is_symlink() or not candidate.is_file():
        return None
    if _file_sha256(candidate) != digest:
        return None
    return str(candidate)


def _twin_file(conn, job: dict):
    """The same recording, already downloaded for another followed playlist:
    one file serves them all, and the apply finds its entry back by path.
    (An event keeps its own file: deleting the event deletes its folder.)"""
    if job["scope"] != "library" or not job["isrc"] or job["deezer_track_id"]:
        return None
    track = repos.get_track(conn, int(job["ref"]))
    if not track or track["match_method"] == "manual" or track.get("selected_local_path"):
        return None
    twins = conn.execute(
        "SELECT id AS content_id, title, duration_ms, isrc, staging_file_path AS path, "
        "(SELECT quality FROM acquisition_jobs "
        "WHERE output_path = staging_file_path ORDER BY id DESC) AS quality "
        "FROM library_tracks WHERE status IN ('ready', 'imported') "
        "AND id != ? AND COALESCE(match_method, '') != 'manual' "
        "AND selected_local_path IS NULL AND UPPER(REPLACE(isrc, '-', '')) = ? "
        "ORDER BY id",
        (track["id"], job["isrc"]),
    )
    return next((
        row for row in twins if staged_file_ok(row["path"])
        and matching.find_recording(track, [dict(row)]) is not None
    ), None)


def _run_acquisition_job(
    deps, job_id: int, progress=None, *, conn=None, cancelled=None, generation=None
) -> dict:
    """Execute one claimed job.

    ``conn`` is the executing thread's own app-DB connection (the persistent
    worker passes its dedicated one; the synchronous HTTP path keeps
    ``deps.conn``). ``deps.lock`` is held only around the validation and
    publish/finalize phases — never across the external download — so the
    API stays responsive while the worker downloads. The lock is an RLock:
    the synchronous path, already inside it, is unaffected.
    """
    conn = deps.conn if conn is None else conn
    job = _job_row(conn, job_id)
    scope = job["scope"]
    ref = job["ref"]
    with deps.lock:
        storage_root = deps.storage_root
    work_dir = acquisition.acquisition_output_dir(storage_root, job_id)
    selector = _job_selector(job)
    if generation is None:
        generation = deps.db_generation

    def paused():
        # Leave the claim intact. The next generation will resume this job
        # using its original ownership and publication checks.
        return generation != deps.db_generation or link_recovery.pending(deps.conn)

    stopped = None  # why the download is not wanted any more, when nobody cancelled it

    def job_cancelled():
        nonlocal stopped
        if cancelled and cancelled():
            return True
        with deps.lock:
            if paused():
                return True
            if scope == "collection":
                return False  # reads every file of the library: checked before publishing
            try:
                current = _acquisition_entry(deps, scope, ref, require_isrc=job["deezer_track_id"] is None, conn=conn)
                if _source_selector(current, job["deezer_track_id"]) != selector:
                    stopped = ConflictError("job_source_intent_changed")
            except (KeyError, ValueError, ConflictError) as exc:
                stopped = exc
            return stopped is not None
    try:
        # Resume point: a previous attempt already published this job's
        # output durably (phase + deterministic destination + hash persisted
        # BEFORE the move). Finish the owner update / relink from that file —
        # never download again, never validate 'is missing' against an owner
        # the crashed attempt already flipped to 'ready'.
        resumed_output = _published_output(job)
        if resumed_output and selector["kind"] == "exact" and job.get("effective_source_item_id") != selector["item_id"]:
            raise ConflictError("published_source_identity_mismatch")
        with deps.lock:
            if paused():
                return job
            twin = _twin_file(conn, job) if resumed_output is None else None
            if twin:
                resumed_output, job = twin["path"], {**job, "quality": twin["quality"]}
            entry = _acquisition_entry(deps, scope, ref, require_isrc=job["deezer_track_id"] is None, conn=conn, published_output=resumed_output)
            if _source_selector(entry, job["deezer_track_id"]) != selector:
                raise ConflictError("job_source_intent_changed")
        if resumed_output is None:
            with deps.lock:
                _require_acquisition_ready(deps, job["provider"], exact=selector["kind"] == "exact")
                arl = deps.secrets.get(acquisition.DEEZER_ARL_SECRET) if job["provider"] == "deezer" else None

            acquisition.reset_job_workspace(storage_root, job_id)
            if progress is not None:
                progress.publish(1, 3)
            if job["provider"] in WEB_PROVIDERS:
                result = deps.web_audio_runner(deps.data_dir, {"operation": "download", "url": selector["url"], "item_id": selector["item_id"], "output_dir": str(work_dir.resolve())}, cancelled=job_cancelled)
            else:
                options = {"track_id": int(job["deezer_track_id"])} if job["deezer_track_id"] is not None else {}
                if selector["kind"] == "exact":
                    options["exact_item"] = True
                result = deps.acquisition_runner(deps.data_dir, arl, entry["isrc"] if not options else None, work_dir, cancelled=job_cancelled, **options)
        with deps.lock:
            if paused():
                return job
            current_job = _job_row(conn, job_id)
            if current_job["claimed_by"] != job["claimed_by"] or _job_selector(current_job) != selector:
                raise ConflictError("job_ownership_changed")
            entry = _acquisition_entry(deps, scope, ref, require_isrc=job["deezer_track_id"] is None, conn=conn, published_output=resumed_output)
            if _source_selector(entry, job["deezer_track_id"]) != selector:
                raise ConflictError("job_source_intent_changed")
            if twin and _twin_file(conn, job) != twin:
                raise ConflictError("recording_changed")
            if resumed_output is None:
                downloaded = Path(result["output_path"])
                if downloaded.is_symlink() or not downloaded.is_file() or not downloaded.resolve().is_relative_to(work_dir.resolve()):
                    raise ValueError("output_outside_workspace")
                effective = result.get("effective_item_id") if job["provider"] != "deezer" else result.get("effective_deezer_track_id")
                if selector["kind"] == "exact" and str(effective) != selector["item_id"]:
                    raise ValueError("source_identity_mismatch")
                quality = result.get("quality") if isinstance(result.get("quality"), int) else None
                destination = None
                if job["published_path"]:
                    # A slot reserved by an interrupted attempt whose move
                    # never landed: reuse it as long as it is still free.
                    candidate = Path(job["published_path"])
                    if (
                        candidate.parent
                        == Path(entry["destination_dir"]).resolve(strict=False)
                        and not candidate.exists()
                    ):
                        destination = candidate
                if destination is None:
                    destination = acquisition.plan_publish_destination(
                        downloaded, entry["destination_dir"],
                        # these sites give no name worth keeping: "audio.m4a"
                        acquisition.audio_filename(entry["artist"], entry["title"], downloaded.suffix)
                        if job["provider"] in WEB_PROVIDERS else None,
                    )
                job = _update_job(
                    conn,
                    job_id,
                    phase="publishing",
                    published_path=str(destination),
                    published_sha256=_file_sha256(downloaded),
                    quality=quality,
                    effective_source_item_id=str(effective) if effective is not None else None,
                    source_properties=json.dumps(result["source_properties"]) if result.get("source_properties") else None,
                    output_properties=json.dumps(result["output_properties"]) if result.get("output_properties") else None,
                    processing=result.get("processing"),
                )
                output_path = str(
                    acquisition.publish_download(
                        downloaded,
                        entry["destination_dir"],
                        destination=destination,
                    )
                )
                quality = (
                    result.get("quality")
                    if isinstance(result.get("quality"), int)
                    else None
                )
            else:
                output_path = resumed_output
                quality = job["quality"]
            if progress is not None:
                progress.publish(2, 3)

            stored_path = None
            status = "downloaded"
            error = None
            # Persist ownership as soon as publication succeeds. If a later
            # DB update fails, the completed file remains discoverable and
            # repairable.
            _update_job(
                conn,
                job_id,
                phase="published",
                output_path=output_path,
                quality=quality,
            )
            if scope in ("library", "event") and entry["status"] not in {"applied", "imported"}:
                table = {"library": "library_tracks", "event": "event_tracks"}[scope]
                choice = ""
                if scope == "event":
                    choice = "chosen_content_id = CASE WHEN chosen_content_id IS NULL THEN NULL ELSE '' END, "
                if job["deezer_track_id"] is not None:
                    choice = "match_method = 'manual', " if scope == "library" else "chosen_content_id = '', "
                conn.execute(
                    f"UPDATE {table} SET {choice}status = 'ready', staging_file_path = ?, "
                    "content_id = NULL, selected_local_path = NULL, selected_local_sha256 = NULL, "
                    "updated_at = datetime('now') WHERE id = ?",
                    (output_path, ref),
                )
            elif scope == "collection" and job["relink"]:
                try:
                    stored_path = missing_service.relink_collection_file(
                        deps.db_path,
                        deps.backups_root,
                        deps.cache(),
                        deps.storage_root,
                        ref,
                        output_path,
                        anlz_consent=bool(job["anlz_consent"]),
                        retention=deps.retention,
                        app_db_path=deps.app_db_path,
                    )
                    status = "relinked"
                except MutationBlockedError:
                    status = "relink_blocked"
                    error = "rekordbox_open"
                except Exception as exc:  # noqa: BLE001 - preserve the completed download
                    status = "relink_failed"
                    error = _acquisition_error_text(exc)
                    log.warning("download %s relink failed: %s", job_id, link_recovery.where(exc))
            job = _update_job(
                conn,
                job_id,
                status=status,
                output_path=output_path,
                stored_path=stored_path,
                error=error,
                quality=quality,
            )
        log.info("download %s of %s ended: %s", job_id, job["provider"], status)
        if progress is not None:
            progress.publish(3, 3)
            progress.done(id=job_id, status=status, output_path=output_path)
        return job
    except Exception as exc:  # noqa: BLE001 - the worker must finalize the claim
        if cancelled and cancelled():
            return _job_row(conn, job_id)  # A restarted worker resumes the interrupted claim.
        exc = stopped or exc
        with deps.lock:
            if paused():
                return job
            remaining_job = conn.execute("SELECT * FROM acquisition_jobs WHERE id = ?", (job_id,)).fetchone()
            if remaining_job is None or remaining_job["claimed_by"] != job["claimed_by"] or _job_selector(dict(remaining_job)) != selector:
                return {"id": job_id, "status": "cancelled", "event_track_id": job["event_track_id"]}
            if scope in ("library", "event") and not isinstance(exc, ConflictError):
                table = {"library": "library_tracks", "event": "event_tracks"}[scope]
                conn.execute(
                    f"UPDATE {table} SET status = 'acquisition_failed', "
                    "updated_at = datetime('now') WHERE id = ? AND status IN ('missing', 'acquisition_failed', 'purchase_link_unavailable')",
                    (ref,),
                )
            error = _acquisition_error_text(exc)
            # the reason code if it is one: a message can quote a title or a path
            log.warning("download %s of %s failed: %s", job_id, job["provider"],
                        error if re.fullmatch("[a-z_]+", error) else link_recovery.where(exc))
            job = _update_job(conn, job_id, status="failed", error=error)
        if progress is not None:
            progress.done(id=job_id, status="failed", error=error)
        return job
    finally:
        acquisition.cleanup_job_workspace(storage_root, job_id)


def _require_acquisition_ready(deps, provider="deezer", *, exact=False) -> None:
    if provider in WEB_PROVIDERS:
        if not deps.settings.get("web_audio_enabled"):
            raise ValueError("web_audio_component_disabled")
        web_status = web_audio.component_status(deps.data_dir)
        if not web_status["installed"]:
            raise ValueError(web_status.get("reason") or "web_audio_component_missing")
        _require_storage(deps)
        return
    if not deps.settings.get("deezer_acquisition_enabled"):
        raise ValueError("deezer_disabled")
    if deps.secrets is None:
        raise ValueError("secrets store is not configured")
    if not deps.secrets.get(acquisition.DEEZER_ARL_SECRET):
        raise ValueError("missing_arl")
    if not acquisition.component_status(deps.data_dir).get("installed"):
        raise ValueError("component_not_installed")
    if exact and "exact_deezer_item" not in acquisition.component_status(deps.data_dir).get("capabilities", []):
        raise ValueError("deezer_component_upgrade_required")
    _require_storage(deps)


def _source_selector(entry, deezer_track_id=None):
    if entry.get("source_item_id"):
        if deezer_track_id is not None and (entry["provider"] != "deezer" or str(deezer_track_id) != entry["source_item_id"]):
            raise ConflictError("exact_source_selector_conflict")
        return {"kind": "exact", "provider": entry["provider"], "item_id": entry["source_item_id"], "url": entry["source_url"]}
    return {"kind": "deezer_association", "track_id": int(deezer_track_id) if deezer_track_id is not None else None,
            "isrc": entry.get("isrc") if deezer_track_id is None else None}


def _job_selector(job):
    return json.loads(job["source_selector"]) if job.get("source_selector") else _source_selector(job, job.get("deezer_track_id"))


def _queue_acquisition_job(deps, body: dict) -> dict:
    """Resolve one owner and make its queued job durable; returns the row.

    Shared by the single-job endpoint and the transactional batch endpoint.
    """
    scope = _require(body, "scope")
    ref = str(body.get("row_id") or body.get("content_id") or body.get("id") or "")
    if not ref:
        raise ValueError("missing required field 'row_id' or 'content_id'")
    # manual pick from the Deezer search panel: download that exact track id
    # (ISRC resolution can land on an unstreamable canonical entry even when
    # the picked re-release is streamable — Martin Solveig "Hello" case)
    deezer_track_id = body.get("deezer_track_id")
    entry = _acquisition_entry(deps, scope, ref, require_isrc=deezer_track_id is None)
    selector = _source_selector(entry, deezer_track_id)
    provider = entry.get("provider", "deezer")
    if body.get("provider", provider) != provider or any(key in body for key in ("source_selector", "source_url", "source_item_id", "url")):
        raise ConflictError("server_owned_source_selector")
    _require_acquisition_ready(deps, provider, exact=selector["kind"] == "exact")
    if selector["kind"] == "exact" and provider == "deezer":
        deezer_track_id = int(selector["item_id"])
    # relink consent is unconditional (missing_service) — gate it BEFORE the
    # download so the client's 428 consent loop re-calls without having
    # wasted a full download on the refused first attempt
    if scope == "collection" and body.get("relink") and not body.get("anlz_consent"):
        raise AnlzConsentRequired(
            "Relinking replaces the file association; cues, beatgrid and "
            "waveform stored in ANLZ files may desynchronize and are NOT "
            "covered by the master.db backup. Explicit consent is required."
        )
    active = deps.conn.execute(
        "SELECT * FROM acquisition_jobs WHERE scope = ? AND ref = ? "
        "AND status IN ('queued', 'running') ORDER BY id LIMIT 1",
        (entry["scope"], entry["ref"]),
    ).fetchone()
    if active is not None:
        if _job_selector(dict(active)) != selector:
            raise ConflictError("active_job_source_conflict")
        return dict(active)
    # Retry with an intact published output (terminal relink_blocked /
    # relink_failed, or a failure after publication): requeue THAT job so it
    # resumes from its file instead of downloading a duplicate.
    previous = deps.conn.execute(
        "SELECT * FROM acquisition_jobs WHERE scope = ? AND ref = ? "
        "AND status IN ('relink_blocked', 'relink_failed', 'failed') "
        "ORDER BY id DESC LIMIT 1",
        (entry["scope"], entry["ref"]),
    ).fetchone()
    if previous is not None and _job_selector(dict(previous)) == selector and _published_output(dict(previous)) is not None:
        deps.conn.execute(
            "UPDATE acquisition_jobs SET status = 'queued', error = NULL, "
            "claimed_by = NULL, claimed_at = NULL, anlz_consent = ?, "
            "updated_at = datetime('now') WHERE id = ?",
            (int(bool(body.get("anlz_consent"))), previous["id"]),
        )
        return _job_row(deps.conn, previous["id"])
    cursor = deps.conn.execute(
        "INSERT INTO acquisition_jobs "
        "(scope, ref, title, artist, isrc, status, event_id, event_track_id, "
        "library_track_id, deezer_track_id, relink, anlz_consent, provider, source_selector) "
        "VALUES (?, ?, ?, ?, ?, 'queued', ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            entry["scope"],
            entry["ref"],
            entry["title"],
            entry["artist"],
            entry["isrc"],
            entry["event_id"],
            entry["event_track_id"],
            entry["library_track_id"],
            int(deezer_track_id) if deezer_track_id is not None else None,
            int(bool(body.get("relink"))),
            int(bool(body.get("anlz_consent"))),
            provider,
            json.dumps(selector, sort_keys=True),
        ),
    )
    return _job_row(deps.conn, cursor.lastrowid)


def acquisition_job_start(deps, request, body):
    job = _queue_acquisition_job(deps, body)
    if body.get("enqueue"):
        return 202, job
    if job["status"] != "queued":
        return job
    _update_job(deps.conn, job["id"], status="running")
    return _run_acquisition_job(
        deps, job["id"], _Progress(deps.bus, "deezer.acquisition")
    )


def acquisition_jobs_batch(deps, request, body):
    """Persist a whole batch in ONE transaction before any execution.

    The persistent worker claims jobs on its own connection, so without the
    transaction it could start the first item while later items were still
    unpersisted — closing the UI mid-batch then silently truncated the
    intended queue.
    """
    items = _require_list(body, "items")
    if len(items) > 1000:
        raise ValueError("acquisition_batch_limit")
    if not all(isinstance(item, dict) for item in items):
        raise ValueError("field 'items' must contain JSON objects")
    deps.conn.execute("BEGIN IMMEDIATE")
    try:
        jobs = [_queue_acquisition_job(deps, item) for item in items]
        deps.conn.execute("COMMIT")
    except BaseException:
        deps.conn.execute("ROLLBACK")
        raise
    return 202, {"jobs": jobs}


def acquisition_jobs_list(deps, request, body):
    """Active queue plus recent terminal jobs, for UI rehydration on reopen."""
    try:
        limit = max(1, min(int(request.query_params.get("recent", 50)), 200))
    except ValueError:
        raise ValueError("recent must be an integer")
    # With where the track stands now: a failure settled since then, or a file
    # already applied, is no longer something to show.
    jobs = (
        "SELECT j.*, e.name AS event_name, COALESCE(t.status, l.status) AS owner_status "
        "FROM acquisition_jobs j LEFT JOIN events e ON e.id = j.event_id "
        "LEFT JOIN event_tracks t ON t.id = j.event_track_id "
        "LEFT JOIN library_tracks l ON l.id = j.library_track_id "
    )
    active = [
        dict(row)
        for row in deps.conn.execute(
            jobs + "WHERE j.status IN ('queued', 'running') ORDER BY j.id"
        )
    ]
    recent = [
        dict(row)
        for row in deps.conn.execute(
            jobs + "WHERE j.status NOT IN ('queued', 'running') ORDER BY j.id DESC LIMIT ?",
            (limit,),
        )
    ]
    return {"active": active, "recent": recent}


# --- duplicates (5.4) ----------------------------------------------------------------


def _streaming_reference(row):
    return bool(row.get("spotify_track_id")) or str(row.get("file_path") or "").startswith(
        SPOTIFY_TRACK_PREFIX
    )


def _duplicate_path(row, storage_root):
    stored = row.get("file_path")
    return resolve_stored_path(stored, storage_root) if stored else None


def _duplicate_file_available(row, storage_root):
    # The cache fingerprint covers master.db and its WAL, not a removable
    # drive. Check the actual path again for each displayed candidate.
    try:
        path = _duplicate_path(row, storage_root)
        return path is not None and path.is_file() and path.stat().st_size > 0
    except OSError:
        return False


def duplicates_list(deps, request, body):
    """Duplicate groups of the cached snapshot, each with the copy to keep
    and the D6 reason for it."""
    rows, groups = _duplicate_groups(deps)
    by_id = {row["content_id"]: row for row in rows}
    selected = source_identity.selected_tracks(deps.conn)
    out = []
    for group in groups:
        members = [
            {**row, "file_missing": not _duplicate_file_available(row, deps.storage_root)}
            for row in (by_id[content_id] for content_id in group.content_ids)
        ]
        for member in members:
            member["unreachable"] = missing_service.unreachable(member, deps.storage_root)
            # keeping this copy is what /resolve would refuse: said beforehand
            member["replaces_selection"] = not source_identity.preserves_selections(
                deps.conn, [c for c in group.content_ids if c != member["content_id"]],
                member, deps.storage_root, selected=selected,
            )
        keeper, reason = dedup.choose_keeper(members)
        blocked_reason = None
        if group.warning:
            blocked_reason = "incompatible_metadata"
        elif sum(bool(m.get("cue_count")) for m in members) > 1:
            blocked_reason = "multiple_cued_tracks"
        elif keeper["file_missing"]:
            blocked_reason = "no_available_file"
        elif any(m.get("cue_count") and m["file_missing"] for m in members):
            blocked_reason = "cued_file_unavailable"
        out.append(
            {
                "key": group.key,
                "method": group.method,
                "confidence": group.confidence,
                "warning": group.warning,
                "blocked_reason": blocked_reason,
                "members": [keeper, *(m for m in members if m is not keeper)],
                "keeper": {"content_id": keeper["content_id"], "reason": reason},
            }
        )
    # The fingerprint goes back to /resolve: its freshness guard then covers
    # exactly what this list displayed.
    return {"groups": out, "fingerprint": deps.cache().current_fingerprint}


def _duplicate_groups(deps):
    _require_rekordbox(deps)
    # streaming references have no file: never duplicate-group members
    rows = [
        r for r in deps.cache().get(deps.storage_root) if not _streaming_reference(r)
    ]
    return rows, dedup.find_duplicate_groups(rows, repos.list_dismissed_groups(deps.conn))


def collection_summary(deps, request, body):
    """How much work each Collection check holds, from the one cached snapshot."""
    rows, groups = _duplicate_groups(deps)
    fixes = smartfixes_run.dry_run(deps.cache(), deps.storage_root)
    lost = [r for r in rows if r["file_missing"]]
    unreachable = sum(
        1 for r in lost if missing_service.unreachable(r, deps.storage_root)
    )
    return {
        "tracks": len(rows),
        "duplicates": len(groups),
        "missing": len(lost) - unreachable,
        "unreachable": unreachable,  # its drive or folder does not answer: not a loss
        "untagged": sum(1 for r in rows if not r["tags"]),
        "metadata": len(fixes["tracks"]),
    }


def duplicates_resolve(deps, request, body):
    """Replace one complete reviewed group. All physical audio stays in place."""
    _require_paths(deps)
    keeper = str(_require(body, "keeper_content_id"))
    losers = [str(c) for c in _require_list(body, "loser_content_ids")]
    ids = {keeper, *losers}
    if len(ids) != len(losers) + 1:
        raise ValueError("the retained and removed content ids must all be distinct")
    expected = _fingerprint_tuple(_require_list(body, "fingerprint"))
    cache = deps.cache()
    rows, groups = _duplicate_groups(deps)
    if expected != cache.current_fingerprint:
        raise StaleSnapshotError("the collection changed since the duplicate scan")
    group = next((g for g in groups if set(g.content_ids) == ids), None)
    if group is None:
        raise StaleSnapshotError("the selection is not a current, complete duplicate group")
    if group.warning:
        raise ConflictError("duplicate_incompatible_metadata")
    by_id = {row["content_id"]: row for row in rows}
    if any(by_id[c].get("cue_count") for c in losers):
        raise ConflictError("duplicate_cues")

    kept_path = _duplicate_path(by_id[keeper], deps.storage_root)
    identity = source_identity.file_identity(kept_path)
    if not identity:
        raise ConflictError("duplicate_unavailable")
    if not source_identity.preserves_selections(deps.conn, losers, by_id[keeper], deps.storage_root):
        raise ConflictError("duplicate_selected_recording")
    files = []
    for loser in losers:
        path = _duplicate_path(by_id[loser], deps.storage_root)
        if path is not None:
            files.append({
                "content_id": loser,
                "path": str(path),
                "result": "kept_keeper_file" if path == kept_path else "kept",
            })

    rotation = BackupRotation()
    change = link_recovery.LinkWrite(
        deps.conn, deps.storage_root, kind="duplicate", keeper=keeper, losers=losers,
        keeper_identity=identity,
    )
    with change, mutate(
        deps.db_path,
        deps.backups_root,
        retention=deps.retention,
        expected_fingerprint=expected,
        open_db=open_rekordbox,
        invalidate_cache=cache.invalidate,
        app_db_path=deps.app_db_path,
        rotation=rotation,
        link_write=change,
        backup_reason="duplicate_resolve",
    ) as db:
        for loser in losers:
            reassign_memberships(db, loser, keeper)
            soft_delete_content(db, loser)
        current_path = _duplicate_path(by_id[keeper], deps.storage_root)
        if current_path != kept_path or source_identity.file_identity(current_path) != identity:
            raise ConflictError("duplicate_unavailable")

    rotation.finish()
    return {"keeper": keeper, "soft_deleted": losers, "files": files}


def duplicates_dismiss(deps, request, body):
    group_key = _require(body, "group_key")
    repos.add_dismissed_group(deps.conn, group_key)  # idempotent (5.4)
    return {"dismissed": group_key}


# --- untagged (5.8) -----------------------------------------------------------------


def untagged_list(deps, request, body):
    _require_rekordbox(deps)
    # A Spotify streaming reference carries no tag by nature, and exported
    # performance playlists rely on it: listing it as removable junk offered
    # to punch holes in playlists Syncbox itself had just written.
    rows = [
        r for r in deps.cache().get(deps.storage_root) if not _streaming_reference(r)
    ]
    tracks = untagged.categorize(
        [r for r in rows if not r["tags"]], [r for r in rows if r["tags"]]
    )
    return {
        "tracks": [
            {
                **{key: track[key] for key in ("content_id", "title", "artist", "category")},
                "unreachable": missing_service.unreachable(track, deps.storage_root),
            }
            for track in tracks
        ],
        # it goes back to /tag: what was read is what gets the tags
        "fingerprint": deps.cache().current_fingerprint,
    }


def untagged_tag(deps, request, body):
    """Give collection entries existing MyTags, each its own (add only, D16):
    {tags: {content_id: [names]}, fingerprint}, as they were reviewed."""
    _require_paths(deps)
    tags = _require(body, "tags")
    expected = _fingerprint_tuple(_require(body, "fingerprint"))
    if not isinstance(tags, dict) or not tags or not all(
        names and isinstance(names, list) for names in tags.values()
    ):
        raise ValueError("field 'tags' must give a list of tags for each content id")
    cache = deps.cache()
    by_id = {row["content_id"]: row for row in cache.get(deps.storage_root)}
    if expected != cache.current_fingerprint:
        raise StaleSnapshotError("the collection changed since the tags were reviewed")
    for content_id in tags:
        row = by_id.get(content_id)
        if row is None:
            raise KeyError(f"unknown content id: {content_id}")
        if _streaming_reference(row) or row["tags"]:
            raise ConflictError(f"content {content_id} is not an untagged local track")
    tag_ids = library_service.library_tag_ids(
        deps.db_path, {str(name) for names in tags.values() for name in names}
    )
    with mutate(
        deps.db_path,
        deps.backups_root,
        retention=deps.retention,
        expected_fingerprint=expected,
        open_db=open_rekordbox,
        invalidate_cache=cache.invalidate,
        app_db_path=deps.app_db_path,
        backup_reason="untagged_tag",
    ) as db:
        for content_id, names in tags.items():
            apply_tag_delta(
                db, content_id, add_tag_ids=[tag_ids[str(name)] for name in names]
            )
    return {"tagged": list(tags)}


def untagged_delete(deps, request, body):
    """Soft-delete untagged Rekordbox rows without deleting any audio file.

    Stale not-found or now-tagged rows are skipped and reported. A file out of
    reach refuses the whole request, as in the missing files. Ownership does
    not affect this reversible database-only operation.
    """
    _require_paths(deps)
    content_ids = dict.fromkeys(str(c) for c in _require_list(body, "content_ids"))
    cache = deps.cache()
    by_id = {row["content_id"]: row for row in cache.get(deps.storage_root)}
    deletable, skipped = [], []
    for content_id in content_ids:
        row = by_id.get(content_id)
        if row is None:
            skipped.append({"content_id": content_id, "reason": "not_found"})
        elif _streaming_reference(row):
            skipped.append({"content_id": content_id, "reason": "streaming"})
        elif row["tags"]:
            skipped.append({"content_id": content_id, "reason": "tagged"})
        elif out := missing_service.unreachable(row, deps.storage_root):
            raise ConflictError(out["reason"])
        else:
            deletable.append(content_id)
    if deletable:
        with mutate(
            deps.db_path,
            deps.backups_root,
            retention=deps.retention,
            expected_fingerprint=cache.current_fingerprint,
            open_db=open_rekordbox,
            invalidate_cache=cache.invalidate,
            app_db_path=deps.app_db_path,
            backup_reason="untagged_remove",
        ) as db:
            for content_id in deletable:
                soft_delete_content(db, content_id)
    return {"soft_deleted": deletable, "skipped": skipped}


# --- smart fixes (5.11) --------------------------------------------------------------


def smartfixes_dry_run(deps, request, body):
    """Read-only preview: snapshot cache only, master.db never opened, RB
    may be running."""
    _require_rekordbox(deps)
    return smartfixes_run.dry_run(deps.cache(), deps.storage_root)


def smartfixes_execute(deps, request, body):
    """Executes EXACTLY the confirmed dry-run payload (B10); the dry-run
    fingerprint re-asserts freshness (stale -> 409) and the payload is
    re-checked server-side against the freshly derived plan."""
    _require_paths(deps)
    dry = {
        "payload": _require_list(body, "payload"),
        "fingerprint": _fingerprint_tuple(_require(body, "fingerprint")),
    }
    return smartfixes_run.execute(
        deps.db_path,
        deps.backups_root,
        deps.cache(),
        deps.storage_root,
        dry,
        retention=deps.retention,
        open_db=open_rekordbox,
        app_db_path=deps.app_db_path,
    )


# --- settings (5.10) -----------------------------------------------------------------


def settings_get(deps, request, body):
    return deps.settings.all()


_PATH_SETTINGS = ("storage_root", "rekordbox_db_path")


def _path_setting_error(key: str, value: str) -> str | None:
    """F15 path checks, shared by PUT /api/settings and the settings import."""
    if key == "storage_root":
        ok, why = validate_directory(value)
        return None if ok else why
    if key == "rekordbox_db_path":
        expanded = Path(value).expanduser()
        ok, why = validate_directory(str(expanded.parent))
        if not ok:
            return f"parent folder {why}"
        if not expanded.is_file():
            return "not found"
    return None


def settings_update(deps, request, body):
    # F15: validate BOTH configured paths before persisting anything; an
    # empty value stays allowed (it means 'not configured yet').
    # An interrupted write is settled with the collection it went to. As long as
    # the configured file is not that one, another can be shown.
    if not body.get("rekordbox_db_path") or len(body) > 1 or link_recovery.is_where_written(
        deps.conn, deps.db_path or ""
    ):
        _require_recovered_links(deps)
    for key in _PATH_SETTINGS:
        value = body.get(key)
        if value:
            why = _path_setting_error(key, value)
            if why:
                raise ValueError(f"{key}: {why}")
    try:
        return deps.settings.update(body)
    except KeyError as exc:
        raise ValueError(str(exc.args[0])) from exc


# --- export/import (5.10 transfer) ----------------------------------------------------


SETTINGS_EXPORT_KIND = "syncbox-settings"


def _body_path(body, *, must_exist=False) -> Path:
    path = Path(_require(body, "path")).expanduser()
    if not path.is_absolute():
        raise ValueError("path must be absolute")
    if must_exist:
        if not path.is_file():
            raise FileNotFoundError(str(path))
    elif not path.parent.is_dir():
        raise ValueError("path: parent folder not found")
    return path


def _export_destination(deps, body):
    """A save-dialog replacement must never displace a live database or backup."""
    dest = _body_path(body)
    resolved = dest.resolve()
    data = deps.data_dir
    protected = {data / "secrets.key", data / "restore-journal.json"}
    for db in (deps.db_path, deps.app_db_path, data / "secrets.db"):
        if db:
            protected.update(Path(f"{db}{suffix}") for suffix in ("", "-wal", "-shm", "-journal"))
    if deps.db_path:
        protected.add(Path(deps.db_path).with_name("masterPlaylists6.xml"))
    if deps.storage_root and resolved.is_relative_to(deps.backups_root.resolve()):
        raise ValueError("choose a destination outside the recovery folder")
    if any(
        resolved == path.resolve() or (dest.exists() and path.exists() and dest.samefile(path))
        for path in protected
    ):
        raise ValueError("choose a destination outside the live application files")
    return dest


def _reach(path: Path, *, write: bool = False) -> None:
    """The first time, macOS asks the user before it opens Documents, the Desktop
    or a drive, and the call waits for the answer. Asked for before the lock, so
    that nothing else waits with it."""
    try:
        if write:
            tempfile.TemporaryFile(dir=path.parent).close()
        else:
            path.open("rb").close()
    except PermissionError as exc:
        raise ConflictError("file_access_denied") from exc


def _machine_paths(deps) -> dict:
    """Where things are on this computer, now: a database that replaces this one
    knows where they were, then or on another computer."""
    paths = {key: deps.settings.get(key) for key in _PATH_SETTINGS}
    return {key: value for key, value in paths.items() if value}


def settings_export(deps, request, body):
    """5.10 settings export: ONE JSON file, written by the sidecar (the
    webview has no fs access). OAuth tokens are not settings - they live in
    the encrypted SecretsStore and are never in this file (3.6)."""
    _reach(_body_path(body), write=True)
    with deps.lock:
        dest = _export_destination(deps, body)
        payload = {
            "kind": SETTINGS_EXPORT_KIND,
            "version": 1,
            "settings": deps.settings.all(),
        }
    with appdb.staged_export(dest, overwrite=True) as staged:
        staged.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    return {"path": str(dest)}


def settings_import(deps, request, body):
    """Apply a settings export. Path values that do not exist on THIS machine
    are skipped and reported, never a wholesale failure (the file may come
    from another machine); unknown keys are skipped the same way."""
    source = _body_path(body, must_exist=True)
    try:
        payload = json.loads(source.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise ValueError("settings_file_unreadable") from exc
    if not isinstance(payload, dict) or payload.get("kind") != SETTINGS_EXPORT_KIND:
        raise ValueError("settings_file_unreadable")
    values = payload.get("settings")
    if not isinstance(values, dict):
        raise TypeError("settings export carries no settings object")
    skipped = {key: "unknown setting" for key in values if key not in SETTINGS_DEFAULTS}
    incoming = {key: value for key, value in values.items() if key in SETTINGS_DEFAULTS}
    for key in _PATH_SETTINGS:
        value = incoming.get(key)
        if value:
            why = _path_setting_error(key, value)
            if why:
                skipped[key] = why
                del incoming[key]
    with deps.lock:
        settings = deps.settings.update(incoming)
    return {"applied": sorted(incoming), "skipped": skipped, "settings": settings}


def data_export(deps, request, body):
    """All-data export (5.10): VACUUM INTO writes one coherent snapshot. An
    existing destination needs the explicit overwrite flag - the UI's native
    save dialog already asked; the sidecar never clobbers silently."""
    _reach(_body_path(body), write=True)
    with deps.lock:
        dest = _export_destination(deps, body)
        with appdb.staged_export(dest, overwrite=body.get("overwrite") is True) as staged:
            appdb.export_data(deps.conn, staged)
            appdb.validate_import_source(staged)
    return {"path": str(dest)}


@contextmanager
def _replace_app_database(deps):
    """Pause SQLite work before replacing the file, including on failed swaps.

    Both endpoints run under deps.lock. Metadata requests outside the lock
    observe the changed generation before touching their connection again.
    A download may still be using its private connection or file workspace,
    even if its queue row has since been deleted. Wait for it to finish.
    """
    worker = deps.acquisition_worker
    # While recovery is pending the worker cannot requeue an orphan from
    # a previous run. Only a genuinely active worker can own it then.
    if (worker is not None and worker.active) or (
        not link_recovery.pending(deps.conn)
        and deps.conn.execute(
            "SELECT 1 FROM acquisition_jobs WHERE status = 'running' LIMIT 1"
        ).fetchone()
    ):
        raise ConflictError("acquisition_active")

    deps.db_generation += 1
    for current in (worker, deps.link_import_worker):
        if current is not None:
            _close_worker_db(current)
    deps.conn.close()
    try:
        yield
    finally:
        deps.conn = appdb.open_app_db(deps.app_db_path)
        deps.settings = Settings(deps.conn)
        # what was found concerned the database that is gone
        deps.recovery_reason = deps.recovery_result = None
        deps._cache = None
        deps._cache_db = None
        performances._ingested.clear()  # the other database may not hold these sets
        # an older one comes without its covers, and a failed swap ended the run
        start_filling_covers(deps)


@contextmanager
def _data_file(deps, body):
    """Keep the checked copy private until the counts or the swap are complete."""
    if deps.app_db_path is None:
        raise ValueError("all-data import needs a file-backed app DB")
    source = _body_path(body, must_exist=True)
    if source.samefile(deps.app_db_path):
        raise ValueError("data_file_live")
    _reach(source)
    with ExitStack() as stack:
        try:
            checked = stack.enter_context(appdb.staged_import(deps.app_db_path, source))
        except ValueError as exc:
            log.warning("data file refused: %s", exc)
            newer = isinstance(exc, appdb.NewerSchemaError)
            raise ValueError("data_file_newer" if newer else "data_file_unreadable") from exc
        yield checked


def data_inspect(deps, request, body):
    """Compare the live data with the exact export the user can confirm."""
    with _data_file(deps, body) as (staged, digest):
        then = appdb.count_file(staged)
    with deps.lock:
        return {"now": appdb.count_rows(deps.conn), "then": then, "sha256": digest}


def data_import(deps, request, body):
    """Only publish the reviewed export and keep this computer's paths."""
    with _data_file(deps, body) as (staged, digest):
        if body.get("sha256") != digest:
            raise StaleSnapshotError("The export changed. Compare the file again before importing.")
        with deps.lock:
            # A write may have been interrupted while the export was being read.
            # Only an explicit paired restore may replace an unresolved journal.
            if link_recovery.pending(deps.conn):
                raise link_recovery.LinkRecoveryRequired("link_recovery_required")
            paths = _machine_paths(deps)
            with _replace_app_database(deps):
                backup = appdb.publish_import(deps.app_db_path, staged, settings=paths)
    log.info("all data replaced, the previous one is in %s", backup.name if backup else "none")
    return {"backup": str(backup) if backup else None}


# --- performances (historique des prestations; owner-approved 17/07/2026) -----------


def _performances_refresh(deps) -> dict:
    """Read-only ingest from master.db - deliberately NOT process-guarded:
    running while Rekordbox plays is the point (crash-proof live view)."""
    with deps.lock:
        if link_recovery.pending(deps.conn):
            return {"ingested": 0}
        if not deps.db_path:
            raise ValueError("configure rekordbox_db_path in Settings first")
        info = performances.refresh(deps.conn, deps.db_path, resolve_metadata=False)
        conn, generation, client = deps.conn, deps.db_generation, deps.spotify_client
        session = _spotify_session(deps)
        signed_in = deps.spotify_auth is None or deps.spotify_auth.connected()
    # The sets are answered now, the names Spotify still owes show on the next
    # poll. One batch at a time; an import can replace the DB while it runs.
    def resolve():
        try:
            performances.resolve_spotify_titles(
                conn, client if signed_in else None, lock=deps.lock, asked=deps.spotify_asked,
                current=lambda: (
                    deps.conn is conn and deps.db_generation == generation
                    and not link_recovery.pending(conn)
                    and client is deps.spotify_client and session == _spotify_session(deps)
                ),
            )
        except Exception as exc:  # noqa: BLE001 - names can wait, the next poll asks again
            log.warning("Spotify titles not resolved (%s)", link_recovery.where(exc))
        finally:
            deps.performance_metadata_lock.release()

    if deps.performance_metadata_lock.acquire(blocking=False):
        threading.Thread(target=resolve, name="syncbox-spotify-titles", daemon=True).start()
    return {"ingested": info["ingested"]}


def performances_list(deps, request, body):
    refresh_info = _performances_refresh(deps)
    include_hidden = request.query_params.get("hidden") == "1"
    with deps.lock:
        return {
            "performances": performances.list_performances(deps.conn, include_hidden),
            **refresh_info,
        }


def performances_live(deps, request, body):
    _performances_refresh(deps)
    with deps.lock:
        return performances.live_status(deps.conn)


def performances_get(deps, request, body):
    return performances.get_performance(
        deps.conn, request.path_params["performance_id"]
    )


def performances_update(deps, request, body):
    performance_id = request.path_params["performance_id"]
    updates = {}
    if "name" in body:
        name = body["name"]
        if name is not None and not isinstance(name, str):
            raise ValueError("name must be a string or null")
        updates["name"] = (name or "").strip() or None
    if "hidden" in body:
        if not isinstance(body["hidden"], bool):
            raise ValueError("hidden must be a boolean")
        updates["hidden"] = int(body["hidden"])
    if "favorite" in body:
        if not isinstance(body["favorite"], bool):
            raise ValueError("favorite must be a boolean")
        updates["favorite"] = int(body["favorite"])
    if "played_on" in body:
        day = body["played_on"]
        updates["played_on"] = date.fromisoformat(day).isoformat() if day else None
    if not updates:
        raise ValueError("nothing to update: send name, hidden, favorite and/or played_on")
    assignments = ", ".join(f"{column} = ?" for column in updates)
    cursor = deps.conn.execute(
        f"UPDATE performances SET {assignments} WHERE id = ?",
        (*updates.values(), performance_id),
    )
    if cursor.rowcount == 0:
        raise KeyError(f"performance {performance_id} not found")
    return performances.get_performance(deps.conn, performance_id)


def _is_exported(deps, playlist: str) -> bool:
    """Whether a reviewed playlist was written: its name was free until then."""
    ro = open_readonly(deps.db_path)
    try:
        return playlist in names_in_folder(ro, performances.EXPORT_FOLDER)
    finally:
        ro.close()


def _performance_export(deps, request) -> tuple[dict, dict]:
    """The export of a set as it would be written now, and the Spotify tracks
    behind the files that are gone."""
    _require_rekordbox(deps)
    performance = performances.get_performance(
        deps.conn, request.path_params["performance_id"]
    )
    # "YYYY-MM-DD - Name": the owner's existing convention inside the
    # Historiques folder (e.g. "2024-01-13 - Rallye Fontainebleau #1"),
    # which also keeps the folder chronologically sorted. The day is the one
    # the list shows, where the set was played: started_at is UTC.
    started = datetime.fromisoformat(performance["started_at"]).replace(tzinfo=timezone.utc)
    day = performance["played_on"] or started.astimezone().date().isoformat()
    content_ids = [t["content_id"] for t in performance["tracks"] if t["content_id"]]
    states = {}
    ro = open_readonly(deps.db_path)
    try:
        for chunk_start in range(0, len(content_ids), 500):
            chunk = content_ids[chunk_start : chunk_start + 500]
            placeholders = ",".join("?" for _ in chunk)
            for row_id, deleted, path in ro.execute(
                f"SELECT ID, rb_local_deleted, FolderPath FROM djmdContent"
                f" WHERE ID IN ({placeholders})",
                chunk,
            ):
                states[str(row_id)] = {
                    "deleted": bool(deleted),
                    "spotify": str(path or "").startswith(SPOTIFY_TRACK_PREFIX),
                }
        taken = names_in_folder(ro, performances.EXPORT_FOLDER)
    finally:
        ro.close()
    links = performances.spotify_links(
        deps.conn, [one for one in content_ids if states.get(one, {"deleted": True})["deleted"]]
    )
    return {
        "folder": performances.EXPORT_FOLDER,
        "playlist": free_name(f"{day} - {performance['name'] or 'Prestation'}", taken),
        "tracks": performances.export_plan(performance["tracks"], states, links),
    }, links


def performances_export_plan(deps, request, body):
    """What the export would write. A read: Rekordbox can be open. With
    ?written=, whether the playlist of a plan sent before is there instead: the
    plan of now cannot tell, its name also follows the name and day of the set."""
    sent = request.query_params.get("written")
    if sent is not None:
        _require_rekordbox(deps)
        return {"written": _is_exported(deps, sent)}
    return _performance_export(deps, request)[0]


def performances_export_playlist(deps, request, body):
    """Export a set as an ordered PLAIN playlist under the 'Historiques'
    folder (owner request 17/07/2026) - the keep-this-set archive. The body
    echoes the plan the user read: anything else than what would be written
    now is refused. Standard write path: mutate guard, so Rekordbox must be
    closed."""
    # taken FIRST, re-asserted by mutate: the plan is the one that is written
    _require_paths(deps)
    expected = fingerprint(deps.db_path)
    plan, links = _performance_export(deps, request)
    if body.get("plan") != plan:
        raise StaleSnapshotError("export_plan_changed")
    kept = [track for track in plan["tracks"] if track["action"] != "missing"]
    if not kept:
        raise ConflictError(
            "none of this performance's tracks are still in the collection"
        )
    cache = deps.cache()
    prepared = False
    # before: a cut leaves this line, and none for the request
    actions = [track["action"] for track in plan["tracks"]]
    log.info(
        "Writing history export: set %d, %d tracks, %d revived, %d streamed, %d missing",
        request.path_params["performance_id"], len(kept),
        *(actions.count(action) for action in ("revive", "stream", "missing")),
    )
    try:
        with mutate(
            deps.db_path,
            deps.backups_root,
            retention=deps.retention,
            expected_fingerprint=expected,
            open_db=partial(open_rekordbox, playlist_xml=True),
            invalidate_cache=cache.invalidate,
            app_db_path=deps.app_db_path,
            backup_reason="performance_export",
        ) as db:
            entries = {}
            for content_id, track in {track["content_id"]: track for track in kept}.items():
                entries[content_id] = content_id
                if track["action"] == "revive":
                    reactivate_content(db, content_id)
                elif track["action"] == "stream":
                    _, duration_ms = links[content_id]
                    entries[content_id] = str(add_streaming_content(
                        db, track["spotify_track_id"], (duration_ms or 0) / 1000 or None).ID)
            ordered = [entries[track["content_id"]] for track in kept]
            folder = ensure_playlist_folder(db, plan["folder"])
            create_plain_playlist(db, plan["playlist"], folder.ID, ordered)
            prepared = True
    except Exception as exc:
        # pyrekordbox commits, then saves the playlist XML: an error there comes
        # after the playlist, and a second try would write another one
        if not prepared or not _is_exported(deps, plan["playlist"]):
            raise
        cache.invalidate()
        log.warning("History export written, then failed (%s)", link_recovery.where(exc))
    return {"playlist": plan["playlist"], "folder": plan["folder"], "tracks": len(kept)}


# --- doctor (5.10/F9) ----------------------------------------------------------------


def doctor_links_recover(deps, request, body):
    return {"status": recover_links(deps)}


def doctor_links_review(deps, request, body):
    """The tracks of an interrupted write as Rekordbox holds them now. Reads
    only, so it works with Rekordbox open: the user can look there too."""
    _require_collection(deps)
    if not link_recovery.pending(deps.conn):
        raise StaleSnapshotError("the interrupted write is already settled")
    try:
        return link_recovery.review(deps.conn, deps.db_path, deps.storage_root)
    except link_recovery.Blocked as exc:
        raise ConflictError("link_journal_unreadable") from exc


def doctor_links_accept(deps, request, body):
    """Settle it on the word of the user, once no proof is possible:
    {token, choices: {id: true if it is the right track, linked as sent}}."""
    token, choices = _require(body, "token"), _require(body, "choices")
    if not isinstance(choices, dict):
        raise ValueError("field 'choices' must give an answer for each track")
    _require_collection(deps)
    status = recover_links(deps)
    if status != "blocked":
        return {"status": status}  # a proof is worth more than an opinion
    operation = link_recovery.describe(deps.conn)
    try:
        kept, left = link_recovery.accept(
            deps.conn, deps.db_path, deps.storage_root, token, choices)
    except link_recovery.Blocked as exc:
        raise ConflictError("link_journal_unreadable") from exc
    _settled(deps, "accepted", operation, kept=kept, left=left)
    return {"status": "accepted"}


def doctor_backups(deps, request, body):
    _require_mounted_storage(deps)  # an unplugged drive is not "no backup"
    root = deps.backups_root
    return {
        "folder": str(root),
        "backups": [
            # what this quick look finds wrong now is worth more than a past check
            {**one, **(deps.checked_backups.get(root / one["name"], {})
                       if one["verification"] == "unchecked" else {})}
            for one in list_backups(root, verify_hashes=False)
        ],
    }


def doctor_backup_check(deps, request, body):
    """Read a backup in full, and say what going back to it would change. Same
    checks as the restore, which makes them again. Outside the lock: a backup
    can weigh hundreds of megabytes."""
    with deps.lock:
        _require_rekordbox(deps)
        _require_mounted_storage(deps)
        root, db_path, app_db = deps.backups_root, Path(deps.db_path), deps.app_db_path
        now = appdb.count_rows(deps.conn)
    name = request.path_params["name"]
    found = {"verified": False}
    answer = {}
    try:
        source, manifest = verify_backup(name, root, db_path)
        copy = source / "syncbox" / Path(app_db).name if app_db else None
        if copy and not copy.is_file():
            raise ValueError("no Syncbox database")
        if copy:
            appdb.validate_restore_source(copy)
        with tempfile.TemporaryDirectory(prefix="syncbox-check-") as directory:
            # never in place: SQLite could leave a file beside it, and the
            # backup would not match its own list of files any more
            for part in source.glob(f"{db_path.name}*"):
                shutil.copyfile(part, Path(directory) / part.name)
            state = live_digests(db_path)
            then_db = Path(directory) / db_path.name
            answer = {
                "now": {**(count_rows(db_path) or {}), **now},
                "then": {
                    **(count_rows(then_db) or {}),
                    **(appdb.count_file(copy) if copy else {}),
                },
                "changed": count_changed(db_path, then_db),
                "live": is_live(manifest, db_path, state),
                # the same as before a restore whose answer was lost: it did
                # not happen. Neither this nor live: nobody can tell
                "state": "+".join(state.values()),
            }
        found = {"verification": "verified", "verified": True}
    except ValueError as exc:
        newer = isinstance(exc, appdb.NewerSchemaError)
        found["verification"] = "newer" if newer else "invalid"
        log.warning("backup %s failed its check: %s", name, exc)
    except FileNotFoundError as exc:
        raise FileNotFoundError("backup_gone") from exc
    except (OSError, sqlite3.Error) as exc:
        # a full disk, or one that does not answer: the copy may be good
        log.warning("backup %s could not be checked: %s", name, link_recovery.where(exc))
        raise ConflictError("backup_unreadable") from exc
    deps.checked_backups[root / name] = found
    return {**found, **answer}


def doctor_restore(deps, request, body):
    _require_rekordbox(deps)
    _require_mounted_storage(deps)
    name = request.path_params["name"]
    backups_root = deps.backups_root
    db_path = deps.db_path
    cache = deps.cache()
    paths = _machine_paths(deps)
    try:
        if deps.app_db_path is None:
            snapshot = restore_backup(
                name, backups_root, db_path, journal_dir=deps.data_dir
            )
        else:
            with _replace_app_database(deps):
                snapshot = restore_backup(
                    name,
                    backups_root,
                    db_path,
                    app_db_path=deps.app_db_path,
                    journal_dir=deps.data_dir,
                    validate_app=appdb.validate_restore_source,
                    prepare_app=lambda staged: appdb.adopt(staged, paths),
                )
    except ValueError as exc:
        log.warning("backup %s was not restored: %s", name, exc)
        newer = isinstance(exc, appdb.NewerSchemaError)
        raise ValueError("backup_newer" if newer else "backup_invalid") from exc
    except FileNotFoundError as exc:
        raise FileNotFoundError("backup_gone") from exc
    cache.invalidate()
    deps._cache = None
    deps._cache_db = None
    return {
        "restored": name,
        # SPEC-01 1.3: restore snapshots the current DB first, so it is
        # itself reversible; None only in the no-live-DB disaster case.
        "pre_restore_snapshot": snapshot.name if snapshot else None,
    }


def doctor_logs(deps, request, body):
    try:
        lines = max(1, min(int(request.query_params.get("lines", 200)), 2000))
    except ValueError:
        raise ValueError("lines must be an integer")
    path = Path(deps.log_path) if deps.log_path else None
    if path is None or not path.is_file():
        return {"configured": False, "lines": []}
    tail: deque[str] = deque(maxlen=lines)
    with open(path, encoding="utf-8", errors="replace") as handle:
        for line in handle:
            tail.append(line.rstrip("\n"))
    return {"configured": True, "path": str(path), "lines": list(tail)}


# --- mytags ----------------------------------------------------------------------


def mytags_get(deps, request, body):
    """MyTag catalog for the TagPicker (SPEC-DESIGN 6; owner-approved route,
    2026-07-07): read-only djmdMyTag names with their parent category
    (categories are the ParentID='root' rows). The write side is unchanged -
    apply still requires library MyTags to pre-exist (5.6)."""
    _require_rekordbox(deps)
    ro = open_readonly(deps.db_path)
    try:
        rows = ro.execute(
            "SELECT ID, Name, ParentID FROM djmdMyTag WHERE rb_local_deleted = 0"
        ).fetchall()
    finally:
        ro.close()
    categories = {
        str(row_id): name for row_id, name, parent in rows if str(parent) == "root"
    }
    tags = sorted(
        (
            {"name": name, "category": categories.get(str(parent))}
            for row_id, name, parent in rows
            if str(parent) != "root" and name
        ),
        key=lambda tag: (tag["category"] or "", tag["name"]),
    )
    return {"tags": tags}


# --- spotify ----------------------------------------------------------------------


_PLAYLISTS_MAX_PAGES = 20  # 50/page bounds one request to 1,000 playlists.


def spotify_playlists(deps, request, body):
    """R5 (owner-approved 2026-07-07): the connected account's playlists for
    the picker that follows a playlist - read-only /me/playlists walk (the existing
    read scopes cover it, 5.9 D3). Link-paste stays the other add path.
    409 spotify_not_connected / 502 spotify_api_error map automatically."""
    client = _sync_client(deps)
    playlists = []
    url = "/me/playlists?limit=50"
    for _ in range(_PLAYLISTS_MAX_PAGES):
        payload = client.get(url)
        for item in payload.get("items") or []:
            if not item or not item.get("id"):
                continue  # Spotify pads deleted playlists with nulls
            images = item.get("images") or []
            page = item.get("items")
            if not isinstance(page, dict):
                page = item.get("tracks") or {}
            playlists.append(
                {
                    "spotify_playlist_id": item["id"],
                    "name": item.get("name") or "",
                    "owner": (item.get("owner") or {}).get("display_name"),
                    "tracks_total": page.get("total") or 0,
                    "image_url": provider_http.artwork_url(images[0].get("url")) if images else None,
                }
            )
        url = payload.get("next")  # absolute URL; SpotifyClient.get accepts it
        if not url:
            break
    return {"playlists": playlists}


def spotify_authorize(deps, request, body):
    if deps.spotify_auth is None or deps.oauth_listener is None:
        return 503, {"error": "oauth not configured"}

    def connect(params):
        result = deps.spotify_auth.handle_callback(params)
        if result.get("ok"):
            start_filling_covers(deps)
        return result

    created = deps.oauth_listener.start(
        connect,
        oauth_lock=None,
        timeout=AUTHORIZATION_TIMEOUT_SECONDS,
    )
    try:
        return {"url": deps.spotify_auth.begin_authorization()}
    except Exception:
        if created:
            deps.oauth_listener.stop()
        raise


def spotify_disconnect(deps, request, body):
    """Disconnect Spotify and delete local playlist relationships.

    The token deletion happens first so a later SQLite failure cannot leave
    Syncbox able to make new Spotify requests. Followed sources and their
    tracks/runs are deleted by cascade. Events remain usable as local
    lifecycle records, with Spotify identifiers detached. Rekordbox and local
    audio files are never opened by this endpoint.

    An interrupted write is verified against these very rows: until it is
    settled, only the session and the artwork go. The first cannot wait, and
    the verification never reads the second.
    """
    if deps.spotify_auth is None:
        return 503, {"error": "oauth not configured"}
    if deps.oauth_listener is not None:
        deps.oauth_listener.stop()
    deps.playlist_reads = {}
    deps.spotify_auth.disconnect()
    with repos.transaction(deps.conn):
        for table in ("sources", "library_tracks", "plays"):
            deps.conn.execute(f"UPDATE {table} SET cover_url = NULL WHERE cover_url IS NOT NULL")
        event_covers = deps.conn.execute("SELECT id, cover_url FROM event_tracks WHERE cover_url IS NOT NULL")
        deps.conn.executemany(
            "UPDATE event_tracks SET cover_url = NULL WHERE id = ?",
            [(key,) for key, url in event_covers if not provider_http.is_deezer_artwork(url)],
        )
        link_imports.clear_spotify_covers(deps.conn)
    if recover_links(deps) == "blocked":
        return {"disconnected": True, "rekordbox_changed": False, "playlists_kept": True}

    counts = {
        "sources": deps.conn.execute("SELECT COUNT(*) FROM sources").fetchone()[0],
        "library_tracks": deps.conn.execute(
            "SELECT COUNT(*) FROM library_tracks"
        ).fetchone()[0],
        "sync_runs": deps.conn.execute("SELECT COUNT(*) FROM sync_runs").fetchone()[0],
        "events_detached": deps.conn.execute(
            "SELECT COUNT(*) FROM events "
            "WHERE spotify_playlist_id IS NOT NULL "
            "AND spotify_playlist_id NOT LIKE 'manual:%'"
        ).fetchone()[0],
        "event_tracks_detached": deps.conn.execute(
            "SELECT COUNT(*) FROM event_tracks WHERE spotify_track_id IS NOT NULL"
        ).fetchone()[0],
        "acquisition_jobs_deleted": deps.conn.execute(
            "SELECT COUNT(*) FROM acquisition_jobs WHERE scope = 'library' OR (scope = 'event' AND (source_selector IS NULL OR json_extract(source_selector, '$.kind') != 'exact'))"
        ).fetchone()[0],
    }
    deps.conn.execute("BEGIN")
    try:
        deps.conn.execute("DELETE FROM sources")
        deps.conn.execute(
            "UPDATE events SET spotify_playlist_id = 'manual:' || slug "
            "WHERE spotify_playlist_id IS NOT NULL "
            "AND spotify_playlist_id NOT LIKE 'manual:%'"
        )
        deps.conn.execute(
            "UPDATE event_tracks SET spotify_track_id = NULL "
            "WHERE spotify_track_id IS NOT NULL"
        )
        deps.conn.execute(
            "DELETE FROM acquisition_jobs WHERE scope = 'library' OR (scope = 'event' AND (source_selector IS NULL OR json_extract(source_selector, '$.kind') != 'exact'))"
        )
        deps.conn.execute("UPDATE event_tracks SET source_provider = NULL, source_item_id = NULL, source_url = NULL, source_import_id = NULL, source_position = NULL WHERE source_provider = 'spotify'")
        deps.conn.execute("DELETE FROM event_link_imports WHERE source_provider = 'spotify'")
        deps.conn.execute("COMMIT")
    except BaseException:
        deps.conn.execute("ROLLBACK")
        raise
    return {"disconnected": True, "rekordbox_changed": False, **counts}


def spotify_playlist_preview(deps, request, body):
    """G5: read-only preview of a playlist to follow, resolved BEFORE
    following. 409 spotify_not_connected / 502 spotify_api_error map
    automatically (404 = private playlist, actionable)."""
    client = _sync_client(deps)
    playlist_id = request.path_params["playlist_id"]
    payload = client.get(f"/playlists/{playlist_id}")
    images = payload.get("images") or []
    page = payload.get("items")
    if not isinstance(page, dict):
        page = payload.get("tracks") or {}
    return {
        "name": payload.get("name"),
        "owner": (payload.get("owner") or {}).get("display_name"),
        "tracks_total": page.get("total") or 0,
        "image_url": provider_http.artwork_url(images[0].get("url")) if images else None,
    }


# --- route table -------------------------------------------------------------------


def routes(deps: Deps) -> list[Route]:
    def r(path: str, handler, methods: list[str], **rules) -> Route:
        return Route(path, _endpoint(deps, path, handler, **rules), methods=methods)

    return [
        r("/api/previews/deezer/{item:int}", previews.deezer, ["GET"], owns_lock=True),
        r("/api/previews/local/{scope}/{ref}", previews.local, ["GET"]),
        r("/api/status", status_get, ["GET"], owns_lock=True),
        r("/api/acquisition/web-audio/install", acquisition_web_component_install, ["POST"], owns_lock=True),
        r("/api/sources", sources_list, ["GET"]),
        r("/api/sources", sources_add, ["POST"]),
        r("/api/sources/sync", sources_sync_all, ["POST"], owns_lock=True),
        r("/api/sources/{source_id:int}", sources_update, ["PATCH"]),
        r("/api/sources/{source_id:int}", sources_remove, ["DELETE"]),
        r("/api/sources/{source_id:int}/sync", sources_sync_one, ["POST"], owns_lock=True),
        r("/api/library/tracks", library_tracks, ["GET"]),
        r("/api/library/apply", library_apply, ["POST"], sends=True),
        r("/api/library/tracks/tags", tracks_tag_delta, ["POST"]),
        r("/api/library/tracks/{track_id:int}/candidates", track_candidates, ["GET"]),
        r("/api/library/tracks/{track_id:int}/match", track_match_manual, ["POST"]),
        r("/api/library/tracks/{track_id:int}/ignore", track_ignore, ["POST"]),
        r("/api/library/tracks/{track_id:int}/restore", track_restore, ["POST"]),
        r("/api/events", events_list, ["GET"]),
        r("/api/events", events_create, ["POST"], owns_lock=True),
        r("/api/events/{event_id:int}", events_get, ["GET"]),
        r("/api/events/{event_id:int}", events_update, ["PATCH"]),
        r("/api/events/{event_id:int}/tracks", events_add_track, ["POST"], owns_lock=True),
        r("/api/events/{event_id:int}/link-imports", events_link_import_start, ["POST"]),
        r("/api/events/{event_id:int}/link-imports", events_link_import_list, ["GET"]),
        r("/api/events/{event_id:int}/link-imports/{import_id:str}", events_link_import_get, ["GET"]),
        r("/api/events/{event_id:int}/link-imports/{import_id:str}", events_link_import_dismiss, ["DELETE"]),
        r("/api/events/{event_id:int}/link-imports/{import_id:str}/commit", events_link_import_commit, ["POST"]),
        r("/api/events/{event_id:int}/link-imports/{import_id:str}/retry", events_link_import_retry, ["POST"]),
        r(
            "/api/events/{event_id:int}/tracks/{track_id:int}",
            events_track_remove,
            ["DELETE"],
        ),
        r(
            "/api/events/{event_id:int}/tracks/{track_id:int}/candidates",
            events_track_candidates,
            ["GET"],
        ),
        r(
            "/api/events/{event_id:int}/tracks/{track_id:int}/facts",
            events_track_facts,
            ["GET"],
        ),
        r(
            "/api/events/{event_id:int}/tracks/{track_id:int}/match",
            events_track_match,
            ["POST"],
        ),
        r(
            "/api/events/{event_id:int}/tracks/{track_id:int}/restore",
            events_track_restore,
            ["POST"],
        ),
        r(
            "/api/events/{event_id:int}/tracks/{track_id:int}/keep",
            events_track_keep,
            ["POST"],
        ),
        r("/api/events/{event_id:int}/refresh", events_refresh, ["POST"], owns_lock=True),
        r("/api/events/{event_id:int}/match", events_match, ["POST"]),
        r("/api/events/{event_id:int}/claim", events_claim, ["POST"]),
        r("/api/events/{event_id:int}/unlisted", events_unlisted, ["GET"]),
        r("/api/events/{event_id:int}/unlisted/trash", events_unlisted_trash, ["POST"]),
        r("/api/events/{event_id:int}/apply", events_apply, ["POST"], sends=True),
        r("/api/events/{event_id:int}/reapply", events_reapply, ["POST"], sends=True),
        r(
            "/api/events/{event_id:int}/tracks/remove",
            events_tracks_remove,
            ["POST"], sends=True,
        ),
        r("/api/events/{event_id:int}/delete", events_delete, ["POST"]),
        r("/api/performances", performances_list, ["GET"], owns_lock=True),
        r("/api/performances/live", performances_live, ["GET"], owns_lock=True),
        r("/api/performances/{performance_id:int}", performances_get, ["GET"]),
        r("/api/performances/{performance_id:int}", performances_update, ["PATCH"]),
        r(
            "/api/performances/{performance_id:int}/export-playlist",
            performances_export_plan,
            ["GET"],
        ),
        r(
            "/api/performances/{performance_id:int}/export-playlist",
            performances_export_playlist,
            ["POST"], sends=True,
        ),
        r("/api/missing/collection/{content_id}/relink", missing_relink, ["POST"]),
        r("/api/missing/collection/{content_id}/remove", missing_remove, ["POST"]),
        r("/api/missing/{scope}", missing_list, ["GET"], owns_lock=True),
        r("/api/missing/{scope}/{row_id:int}/status", missing_status, ["POST"]),
        r("/api/acquisition/deezer", acquisition_status, ["GET"]),
        r("/api/acquisition/deezer/search", acquisition_deezer_search, ["GET"], owns_lock=True),
        r("/api/acquisition/deezer/arl", acquisition_arl_set, ["PUT"]),
        r("/api/acquisition/deezer/arl", acquisition_arl_delete, ["DELETE"], waits=False),
        r(
            "/api/acquisition/component/install",
            acquisition_component_install,
            ["POST"], owns_lock=True,
        ),
        r("/api/acquisition/jobs", acquisition_job_start, ["POST"]),
        r("/api/acquisition/jobs", acquisition_jobs_list, ["GET"]),
        r("/api/acquisition/jobs/batch", acquisition_jobs_batch, ["POST"]),
        r("/api/acquisition/jobs/{job_id:int}", acquisition_job_get, ["GET"]),
        r("/api/duplicates", duplicates_list, ["GET"]),
        r("/api/collection/summary", collection_summary, ["GET"]),
        r("/api/duplicates/resolve", duplicates_resolve, ["POST"], sends=True),
        r("/api/duplicates/dismiss", duplicates_dismiss, ["POST"]),
        r("/api/untagged", untagged_list, ["GET"]),
        r("/api/untagged/tag", untagged_tag, ["POST"]),
        r("/api/untagged/delete", untagged_delete, ["POST"]),
        r("/api/smartfixes", smartfixes_dry_run, ["GET"]),
        r("/api/smartfixes/execute", smartfixes_execute, ["POST"]),
        r("/api/mytags", mytags_get, ["GET"]),
        r("/api/settings", settings_get, ["GET"]),
        r("/api/settings", settings_update, ["PUT"], waits=False),
        r("/api/settings/export", settings_export, ["POST"], owns_lock=True, waits=False),
        r("/api/settings/import", settings_import, ["POST"], owns_lock=True),
        r("/api/data/export", data_export, ["POST"], owns_lock=True, waits=False),
        r("/api/data/inspect", data_inspect, ["POST"], owns_lock=True),
        r("/api/data/import", data_import, ["POST"], owns_lock=True),
        r("/api/doctor/links/recover", doctor_links_recover, ["POST"], waits=False),
        r("/api/doctor/links/review", doctor_links_review, ["GET"]),
        r("/api/doctor/links/accept", doctor_links_accept, ["POST"], waits=False),
        r("/api/doctor/backups", doctor_backups, ["GET"]),
        r("/api/doctor/backups/{name}/check", doctor_backup_check, ["GET"], owns_lock=True),
        r("/api/doctor/backups/{name}/restore", doctor_restore, ["POST"], waits=False),
        r("/api/doctor/logs", doctor_logs, ["GET"]),
        r("/api/spotify/authorize", spotify_authorize, ["GET"]),
        r("/api/spotify/session", spotify_disconnect, ["DELETE"], waits=False),
        r("/api/spotify/playlists", spotify_playlists, ["GET"], owns_lock=True),
        r(
            "/api/spotify/playlists/{playlist_id}/preview",
            spotify_playlist_preview,
            ["GET"],
            owns_lock=True,
        ),
    ]
