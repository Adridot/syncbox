"""Spotify auth (OAuth PKCE, read-only) and Web API client
(SPEC-UNIFIED 5.9/6.10, SPEC-01 2.5, research 06 section 2).

Hard rules implemented here:
- Authorization Code + PKCE (S256) ONLY - no client secret exists anywhere
  (D3); scopes are read-only playlist scopes;
- redirect_uri is the hardcoded constant, used verbatim in BOTH the
  authorize and the token calls, NEVER derived from any incoming request
  (the browser may rewrite 127.0.0.1 to localhost; that must not matter);
- token refresh preserves the stored refresh_token when the response omits
  one;
- bounded retry, up to 4 attempts with short Retry-After waits between requests.
  Quota exhaustion terminates immediately. 401 forces
  ONE refresh and only on the first attempt (otherwise a refresh loop);
  204 yields {}; >= 400 raises with status_code preserved; 404 carries the
  actionable "connect your account" message.

Transport: provider_http.request (bounded, certifi roots), injectable for tests.
"""

import base64
import hashlib
import http.client
import json
import logging
import re
import secrets as pysecrets
import threading
import time
import urllib.parse

from syncbox import provider_http

log = logging.getLogger(__name__)

AUTHORIZE_URL = "https://accounts.spotify.com/authorize"
TOKEN_URL = "https://accounts.spotify.com/api/token"
API_BASE = "https://api.spotify.com/v1"
REDIRECT_URI = "http://127.0.0.1:8765/callback"  # exact dashboard match; never derived
SCOPES = "playlist-read-private playlist-read-collaborative"
MAX_ATTEMPTS = 4
MAX_RETRY_WAIT_SECONDS = 10
TRACKS_PER_REQUEST = 100
AUTHORIZATION_TIMEOUT_SECONDS = 120

ACCESS_TOKEN = "spotify.access_token"
REFRESH_TOKEN = "spotify.refresh_token"

# THE canonical streaming-reference prefix: every site that detects or
# parses a Rekordbox Spotify reference goes through these two names.
SPOTIFY_TRACK_PREFIX = "spotify:track:"

# Anonymous title fallback when no Spotify session exists: the public oEmbed
# endpoint returns the track title (no artist field) without any token.
_OEMBED_URL = "https://open.spotify.com/oembed?url=https://open.spotify.com/track/"
_OEMBED_BATCH = 50  # per call; leftovers retry on the caller's next pass


def spotify_id_from_path(path) -> str | None:
    """'spotify:track:<id>' -> '<id>'; None for anything else (incl. None)."""
    text = str(path) if path is not None else ""
    if not text.startswith(SPOTIFY_TRACK_PREFIX):
        return None
    return text[len(SPOTIFY_TRACK_PREFIX):] or None


def scrub_obfuscated(text):
    """Rekordbox obfuscates streaming metadata as '$A7:v1:...' - store NULL."""
    if not text or str(text).startswith("$A"):
        return None
    return text


class SpotifyApiError(RuntimeError):
    def __init__(self, status_code: int, message: str, error_code: str | None = None):
        self.status_code = status_code
        self.error_code = error_code
        super().__init__(message)


class _TokenTransportError(RuntimeError):
    """The authorization request failed while calling the transport."""


class NotConnectedError(RuntimeError):
    """No Spotify session: begin_authorization() must run first."""


def _default_transport(url, data=None, headers=None, method="GET"):
    """(status_code, headers dict, body bytes) - never raises on HTTP >= 400."""
    status, response_headers, body, _ = provider_http.request(
        url, data=data, headers=headers, method=method,
        hosts={"api.spotify.com", "accounts.spotify.com", "open.spotify.com"},
    )
    return status, response_headers, body


class SpotifyAuth:
    """PKCE flow state + token storage in the encrypted SecretsStore."""

    def __init__(
        self, client_id_getter, secrets, transport=_default_transport, clock=time.monotonic,
        *, state_lock=None,
    ):
        self._client_id = client_id_getter
        self._secrets = secrets
        # The link-import worker uses the client outside the API lock; PKCE
        # rotates refresh tokens, so two concurrent refreshes would revoke
        # the session (invalid_grant on the second one).
        self._state_lock = state_lock or threading.RLock()
        self._refresh_lock = threading.Lock()
        self._attempt = None
        self._pending_client = None
        self.session_generation = 0
        self._transport = transport
        self._clock = clock
        self._verifier = None
        self._state = None
        self._deadline = None
        self._authorization_result = None

    def begin_authorization(self) -> str:
        """Return the authorize URL to open in the user's browser."""
        with self._state_lock:
            return self._begin_authorization()

    def _begin_authorization(self):
        self._pending_client = self._client_id()
        self._attempt = object()
        self._verifier = base64.urlsafe_b64encode(pysecrets.token_bytes(64)).rstrip(
            b"="
        ).decode()
        challenge = base64.urlsafe_b64encode(
            hashlib.sha256(self._verifier.encode()).digest()
        ).rstrip(b"=").decode()
        self._state = pysecrets.token_urlsafe(16)
        self._deadline = self._clock() + AUTHORIZATION_TIMEOUT_SECONDS
        self._authorization_result = None
        params = {
            "client_id": self._pending_client,
            "response_type": "code",
            "redirect_uri": REDIRECT_URI,
            "scope": SCOPES,
            "code_challenge_method": "S256",
            "code_challenge": challenge,
            "state": self._state,
        }
        return f"{AUTHORIZE_URL}?{urllib.parse.urlencode(params)}"

    def handle_callback(self, params: dict) -> dict:
        """Claim once under the state lock, then exchange without blocking the API."""
        with self._state_lock:
            self._expire_pending()
            if self._authorization_result == "expired":
                return {"ok": False, "error": "state_expired"}
            received = params.get("state")
            if (
                self._state is None or not isinstance(received, str)
                or not received.isascii() or not pysecrets.compare_digest(received, self._state)
            ):
                return {"ok": False, "error": "state_mismatch"}
            attempt, client_id, verifier = self._attempt, self._pending_client, self._verifier
            self._state = self._verifier = None
            if "error" in params:
                return self._finish(params["error"] or "authorization_denied")
            if not params.get("code"):
                return self._finish("missing_code")
            if not verifier:
                return self._finish("missing_verifier")

        error = None
        try:
            tokens = self._token_request(
                client_id=client_id, grant_type="authorization_code",
                code=params["code"], redirect_uri=REDIRECT_URI, code_verifier=verifier,
            )
        except SpotifyApiError as exc:
            error = f"token_exchange_failed_{exc.status_code}"
        except _TokenTransportError:
            error = "token_exchange_unreachable"
        except Exception as exc:  # noqa: BLE001 - finish a consumed callback without leaking payloads
            log.warning("Spotify authorization failed (%s)", type(exc).__name__)
            error = "token_exchange_failed"

        with self._state_lock, self._refresh_lock:
            self._expire_pending()
            if self._authorization_result == "expired":
                return {"ok": False, "error": "state_expired"}
            if attempt is not self._attempt:
                return {"ok": False, "error": "state_mismatch"}
            if error:
                return self._finish(error)
            try:
                if client_id != self._client_id():
                    return self._finish("client_changed")
                self._secrets.set_many(tokens)
            except Exception as exc:  # noqa: BLE001 - report only the local failure class
                log.warning("Spotify session storage failed (%s)", type(exc).__name__)
                return self._finish("token_exchange_failed")
            self.session_generation += 1
            return self._finish()

    def _finish(self, error=None):
        if error:
            # it comes from the address of the callback: only a code is logged
            code = error if re.fullmatch("[a-z0-9_]{1,60}", str(error)) else "unknown"
            log.warning("Spotify authorization ended: %s", code)
        self._attempt = self._pending_client = self._deadline = None
        self._state = self._verifier = None
        self._authorization_result = "error" if error else "ok"
        return {"ok": False, "error": error} if error else {"ok": True}

    def authorization_status(self) -> dict:
        """Non-secret status for the UI polling the current PKCE attempt."""
        with self._state_lock:
            self._expire_pending()
            return {"pending": self._attempt is not None, "result": self._authorization_result}

    def _expire_pending(self) -> None:
        if self._deadline is not None and self._clock() >= self._deadline:
            self._finish("state_expired")
            self._authorization_result = "expired"

    def connected(self) -> bool:
        """Token presence only - no network call (feeds GET /api/status, G1)."""
        return self._secrets.get(REFRESH_TOKEN) is not None

    def disconnect(self) -> None:
        """Forget the local Spotify session and any pending PKCE exchange."""
        # A refresh must finish publishing its tokens before we erase them.
        with self._state_lock, self._refresh_lock:
            self.session_generation += 1
            self._finish()
            self._authorization_result = None
            self._secrets.delete_many([ACCESS_TOKEN, REFRESH_TOKEN])

    def refresh(self, stale_token: str | None = None) -> None:
        """``stale_token``: the access token that just got a 401; when another
        thread already replaced it, this refresh is redundant and skipped."""
        # Always acquire the settings lock before the refresh lock.
        with self._state_lock:
            client_id, generation = self._client_id(), self.session_generation
        with self._refresh_lock:
            if generation != self.session_generation:
                raise NotConnectedError("Spotify session changed")
            if stale_token is not None and self._secrets.get(ACCESS_TOKEN) not in (None, stale_token):
                return
            refresh_token = self._secrets.get(REFRESH_TOKEN)
            if not refresh_token:
                raise NotConnectedError("no refresh token stored")
            try:
                tokens = self._token_request(
                    client_id=client_id, grant_type="refresh_token", refresh_token=refresh_token
                )
                self._secrets.set_many(tokens)
            except SpotifyApiError as exc:
                if exc.error_code != "invalid_grant":
                    raise
                log.warning("Spotify session dropped: invalid_grant")
                self._secrets.delete_many([ACCESS_TOKEN, REFRESH_TOKEN])
                self.session_generation += 1
                raise NotConnectedError(
                    "Spotify authorization expired or was revoked; reconnect the account"
                ) from None

    def access_token(self) -> str:
        token = self._secrets.get(ACCESS_TOKEN)
        if not token:
            raise NotConnectedError("no access token stored")
        return token

    def _token_request(self, **fields) -> dict:
        try:
            status, _headers, body = self._transport(
                TOKEN_URL,
                data=urllib.parse.urlencode(fields).encode(),
                headers={"Content-Type": "application/x-www-form-urlencoded"},
                method="POST",
            )
        except (OSError, http.client.HTTPException) as exc:
            # Preserve the existing refresh error contract for API callers.
            if fields["grant_type"] != "authorization_code":
                raise
            raise _TokenTransportError() from exc
        if status >= 400:
            try:
                error_code = json.loads(body).get("error")
            except (json.JSONDecodeError, AttributeError):
                error_code = None
            raise SpotifyApiError(
                status, f"token endpoint returned {status}", error_code=error_code
            )
        payload = json.loads(body)
        tokens = {ACCESS_TOKEN: payload["access_token"]}
        # An exchange starts a new session. Only a refresh may keep an old token.
        if fields["grant_type"] == "authorization_code" or payload.get("refresh_token"):
            tokens[REFRESH_TOKEN] = payload["refresh_token"]
        if not all(isinstance(value, str) and value for value in tokens.values()):
            raise ValueError("invalid Spotify response")
        return tokens


def _rate_limit(headers, body):
    retry = next((v for k, v in headers.items() if k.lower() == "retry-after"), 1)
    try:
        delay = max(1, int(retry))
    except (TypeError, ValueError, OverflowError):
        delay = 1
    try:
        payload = body if isinstance(body, dict) else json.loads(body)
        quota = payload.get("error", {}).get("reason") == "QUOTA_EXCEEDED"
    except (ValueError, TypeError, AttributeError):
        quota = False
    return delay, "QUOTA_EXCEEDED" if quota else None


class SpotifyClient:
    """Read-only Web API calls with the bounded 5.9 retry ladder."""

    def __init__(self, auth: SpotifyAuth, transport=_default_transport, sleep=time.sleep):
        self._auth = auth
        self._transport = transport
        self._sleep = sleep
        self._limit_lock = threading.Lock()
        self._retry_until = 0
        self._limit_code = None

    def get(self, path: str, *, retry=True, before_request=None) -> dict:
        url = path if path.startswith("http") else f"{API_BASE}{path}"
        parsed = provider_http.validate_url(url, {"api.spotify.com"})
        if not parsed.path.startswith("/v1/"):
            raise ValueError("unsupported_spotify_api_path")
        for attempt in range(MAX_ATTEMPTS):
            if before_request is not None:
                before_request()
            with self._limit_lock:
                if time.monotonic() < self._retry_until:
                    raise SpotifyApiError(429, "provider_rate_limited", self._limit_code)
            token = self._auth.access_token()
            status, headers, body = self._transport(
                url,
                headers={"Authorization": f"Bearer {token}"},
            )
            if status == 401:
                # Force ONE refresh, only on the first attempt; a 401 later in
                # the ladder means refresh did not help - never loop refreshes.
                if attempt == 0:
                    self._auth.refresh(stale_token=token)
                    continue
                raise SpotifyApiError(401, "unauthorized after refresh")
            if status == 429:
                delay, code = _rate_limit(headers, body)
                with self._limit_lock:
                    deadline = time.monotonic() + min(delay, 2**53)
                    if deadline >= self._retry_until:
                        self._retry_until, self._limit_code = deadline, code
                wait = delay + attempt
                if code or not retry or wait > MAX_RETRY_WAIT_SECONDS or attempt + 1 == MAX_ATTEMPTS:
                    raise SpotifyApiError(429, "provider_rate_limited", code)
                self._sleep(wait)
                with self._limit_lock:
                    if self._retry_until == deadline:
                        self._retry_until = 0
                continue
            if status == 204:
                return {}
            if status == 404:
                # Spotify's Web API 404s all
                # editorial/algorithmic playlists (37i9dQZF*) since Nov 2024;
                # connecting an account does not help, say so.
                if "/playlists/37i9dQZF" in url:
                    raise SpotifyApiError(
                        404,
                        "This is a Spotify-owned editorial playlist; the "
                        "Spotify API no longer exposes these (since Nov 2024).",
                    )
                if "/playlists/" in url:
                    raise SpotifyApiError(
                        404,
                        "Playlist not found or private. Connect your Spotify "
                        "account to access your private playlists.",
                    )
                raise SpotifyApiError(404, "Spotify resource not found")
            if status >= 400:
                raise SpotifyApiError(status, f"Spotify API error {status}")
            return json.loads(body)
        raise SpotifyApiError(429, "rate limited after retries")


def cover_of(album):
    """The smallest artwork of an album payload (rows are 30 px high).
    Spotify lists the widest first."""
    images = album.get("images") if isinstance(album, dict) else None
    if not isinstance(images, list) or not images or not isinstance(images[-1], dict):
        return None
    return provider_http.artwork_url(images[-1].get("url"))


def get_track(client, track_id):
    """One track, asked for once, or None when only this id is at fault: removed
    or malformed. Any other refusal concerns the next ones too, and is raised."""
    path = "/tracks/" + urllib.parse.quote(str(track_id), safe="")
    try:
        return client.get(path, retry=False) if isinstance(client, SpotifyClient) else client.get(path)
    except SpotifyApiError as exc:
        if exc.status_code in {400, 404}:
            return None
        raise


def iter_track_covers(client, ids):
    """Yield the covers from one batch, or each successful individual fallback."""
    if len(ids) > 1:
        query = ",".join(urllib.parse.quote(track_id, safe="") for track_id in ids)
        try:
            response = client.get(f"/tracks?ids={query}")
        except SpotifyApiError as exc:
            # One malformed ID can invalidate the request. Never fan out a
            # rate limit, authorization failure or outage into individual reads.
            if exc.status_code not in (400, 404):
                raise
        else:
            tracks = response.get("tracks") if isinstance(response, dict) else None
            if not isinstance(tracks, list) or len(tracks) != len(ids):
                raise ValueError("invalid_spotify_track_batch")
            # Unavailable tracks occupy their original slots as null.
            yield {
                track_id: cover_of(track.get("album"))
                for track_id, track in zip(ids, tracks, strict=True)
                if isinstance(track, dict) and track.get("id") == track_id
            }
            return

    for track_id in ids:
        track = get_track(client, track_id)
        if isinstance(track, dict) and track.get("id", track_id) == track_id:
            yield {track_id: cover_of(track.get("album"))}


def resolve_track_meta(ids, client, transport=None, *, on_attempt=None) -> dict:
    """Spotify track ids -> {id: {"title", "artist", ...}}, the one shared
    resolution ladder (Prestations history, event track additions):
    - a session -> bounded individual GET /tracks/{id}, title AND
      artist, plus duration_ms/isrc for consumers that keep them;
    - no session, or the API ladder failing -> the anonymous oEmbed
      endpoint, title only, at most _OEMBED_BATCH ids; a network error
      stops that loop silently.
    Best-effort: never raises, unresolved ids are absent from the result
    (completed requests keep their metadata), callers retry later.
    ``on_attempt`` reports only attempted IDs so callers can rotate retries
    without skipping IDs excluded by the request or elapsed-time limit."""
    ids = list(dict.fromkeys(track_id for track_id in ids if track_id))[:50]
    out = {}
    deadline = time.monotonic() + 20
    if client is not None:
        for track_id in ids:
            if time.monotonic() >= deadline:
                break
            if on_attempt is not None:
                on_attempt(track_id)
            try:
                track = get_track(client, track_id)
                if track and track.get("name"):
                    out[track_id] = {
                        "title": track.get("name"),
                        "artist": ", ".join(a.get("name", "") for a in track.get("artists", [])) or None,
                        "duration_ms": track.get("duration_ms"),
                        "isrc": (track.get("external_ids") or {}).get("isrc"),
                        "cover_url": cover_of(track.get("album")),
                    }
            except Exception:  # noqa: BLE001 - metadata enrichment is best effort
                break
    transport = transport or _default_transport
    for track_id in [i for i in ids if i not in out][:_OEMBED_BATCH]:
        if time.monotonic() >= deadline:
            break
        if on_attempt is not None:
            on_attempt(track_id)
        try:
            status, _headers, body = transport(_OEMBED_URL + urllib.parse.quote(str(track_id), safe=""))
            if status != 200:
                continue
            title = json.loads(body).get("title")
        except Exception:  # noqa: BLE001 - keep the metadata already resolved
            break  # offline: stop trying, the caller retries later
        if title:
            out[track_id] = {"title": title, "artist": None}
    return out
