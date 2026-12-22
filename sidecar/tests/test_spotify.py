"""Tests for Spotify PKCE auth and the bounded retry ladder
(SPEC-UNIFIED 5.9, SPEC-01 2.5, research 06 section 2)."""

import base64
import hashlib
import json
import threading
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from syncbox import spotify
from syncbox.spotify import (
    REDIRECT_URI,
    SCOPES,
    NotConnectedError,
    SpotifyApiError,
    SpotifyAuth,
    SpotifyClient,
)


class FakeSecrets(dict):
    def get(self, name):  # type: ignore[override]
        return super().get(name)

    def set(self, name, value):
        self[name] = value

    def set_many(self, values):
        for name, value in values.items():
            self.set(name, value)

    def delete_many(self, names):
        for name in names:
            self.delete(name)

    def delete(self, name):
        self.pop(name, None)


class FakeTransport:
    """Scripted (status, headers, body) responses; records every call."""

    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []

    def __call__(self, url, data=None, headers=None, method="GET"):
        self.calls.append(
            {"url": url, "data": data, "headers": headers or {}, "method": method}
        )
        return self.responses.pop(0)


def token_response(access="acc-1", refresh="ref-1"):
    payload = {"access_token": access}
    if refresh is not None:
        payload["refresh_token"] = refresh
    return (200, {}, json.dumps(payload).encode())


def make_auth(*responses, secrets=None, clock=None):
    transport = FakeTransport(*responses)
    secrets = secrets if secrets is not None else FakeSecrets()
    kwargs = {"transport": transport}
    if clock is not None:
        kwargs["clock"] = clock
    auth = SpotifyAuth(lambda: "client-123", secrets, **kwargs)
    return auth, transport, secrets


# --- PKCE authorization ------------------------------------------------------


def test_begin_authorization_builds_s256_url():
    auth, _, _ = make_auth()
    url = auth.begin_authorization()
    params = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))
    assert params["client_id"] == "client-123"
    assert params["response_type"] == "code"
    assert params["redirect_uri"] == REDIRECT_URI == "http://127.0.0.1:8765/callback"
    assert params["scope"] == SCOPES == "playlist-read-private playlist-read-collaborative"
    assert params["code_challenge_method"] == "S256"
    expected = (
        base64.urlsafe_b64encode(hashlib.sha256(auth._verifier.encode()).digest())
        .rstrip(b"=")
        .decode()
    )
    assert params["code_challenge"] == expected
    assert params["state"]


def test_callback_exchanges_code_with_hardcoded_redirect_uri():
    auth, transport, secrets = make_auth(token_response())
    auth.begin_authorization()
    result = auth.handle_callback({"code": "code-1", "state": auth._state})
    assert result == {"ok": True}
    call = transport.calls[0]
    body = dict(urllib.parse.parse_qsl(call["data"].decode()))
    assert call["url"] == spotify.TOKEN_URL
    assert body["grant_type"] == "authorization_code"
    assert body["redirect_uri"] == REDIRECT_URI  # hardcoded, never from request
    assert body["code_verifier"]
    assert body["client_id"] == "client-123"
    assert "client_secret" not in body  # PKCE only, D3
    assert secrets.get(spotify.ACCESS_TOKEN) == "acc-1"
    assert secrets.get(spotify.REFRESH_TOKEN) == "ref-1"
    assert auth._state is None
    assert auth._verifier is None
    assert auth.authorization_status() == {"pending": False, "result": "ok"}


def test_callback_rejects_state_mismatch_error_and_missing_code():
    auth, _, _ = make_auth()
    auth.begin_authorization()
    assert auth.handle_callback({"code": "c", "state": "WRONG"}) == {
        "ok": False,
        "error": "state_mismatch",
    }
    assert auth.handle_callback({"error": "access_denied"}) == {
        "ok": False,
        "error": "state_mismatch",
    }
    auth.begin_authorization()
    assert auth.handle_callback(
        {"error": "access_denied", "state": auth._state}
    ) == {"ok": False, "error": "access_denied"}
    assert auth._state is None
    assert auth._verifier is None
    auth.begin_authorization()
    assert auth.handle_callback({"state": auth._state}) == {
        "ok": False,
        "error": "missing_code",
    }
    assert auth.authorization_status() == {"pending": False, "result": "error"}


def test_callback_transport_failure_ends_attempt_as_error():
    auth, _, _ = make_auth()

    def unreachable(*args, **kwargs):
        raise TimeoutError("provider_timeout")

    auth._transport = unreachable
    auth.begin_authorization()
    state = auth._state
    assert auth.handle_callback({"code": "c", "state": state}) == {
        "ok": False,
        "error": "token_exchange_unreachable",
    }
    assert auth.authorization_status() == {"pending": False, "result": "error"}


@pytest.mark.parametrize("cause", ["invalid-response", "local-storage"])
def test_callback_non_transport_failure_ends_without_network_diagnosis(cause, caplog):
    response = (200, {}, b"{") if cause == "invalid-response" else token_response()
    auth, _, store = make_auth(response)
    if cause == "local-storage":
        def unavailable(*args):
            raise OSError("fixture disk full")

        store.set = unavailable

    auth.begin_authorization()
    assert auth.handle_callback({"code": "c", "state": auth._state}) == {
        "ok": False,
        "error": "token_exchange_failed",
    }
    assert auth.authorization_status() == {"pending": False, "result": "error"}
    assert "fixture disk full" not in caplog.text


def test_authorization_state_expires_with_the_ui_poll_window():
    now = [100.0]
    auth, _, _ = make_auth(clock=lambda: now[0])
    auth.begin_authorization()
    state = auth._state
    assert auth.authorization_status() == {"pending": True, "result": None}

    now[0] += spotify.AUTHORIZATION_TIMEOUT_SECONDS

    assert auth.handle_callback({"code": "late", "state": state}) == {
        "ok": False,
        "error": "state_expired",
    }
    assert auth.authorization_status() == {"pending": False, "result": "expired"}
    assert auth._state is None
    assert auth._verifier is None


def test_disconnect_clears_tokens_and_pending_pkce_state():
    secrets = FakeSecrets()
    secrets.set(spotify.ACCESS_TOKEN, "access")
    secrets.set(spotify.REFRESH_TOKEN, "refresh")
    auth, _, _ = make_auth(secrets=secrets)
    auth.begin_authorization()

    auth.disconnect()
    auth.disconnect()  # idempotent

    assert auth.connected() is False
    assert secrets.get(spotify.ACCESS_TOKEN) is None
    assert secrets.get(spotify.REFRESH_TOKEN) is None
    assert auth._state is None
    assert auth._verifier is None
    assert auth.authorization_status() == {"pending": False, "result": None}


def test_no_client_secret_anywhere_in_module():
    assert "client_secret" not in Path(spotify.__file__).read_text().replace(
        '"client_secret" not in body', ""
    )


# --- refresh -----------------------------------------------------------------


def test_refresh_preserves_absent_refresh_token():
    secrets = FakeSecrets()
    secrets.set(spotify.REFRESH_TOKEN, "ref-original")
    auth, transport, secrets = make_auth(
        token_response(access="acc-2", refresh=None), secrets=secrets
    )
    auth.refresh()
    assert secrets.get(spotify.ACCESS_TOKEN) == "acc-2"
    assert secrets.get(spotify.REFRESH_TOKEN) == "ref-original"  # preserved (5.9)
    body = dict(urllib.parse.parse_qsl(transport.calls[0]["data"].decode()))
    assert body["grant_type"] == "refresh_token"


def test_refresh_overwrites_when_rotated():
    secrets = FakeSecrets()
    secrets.set(spotify.REFRESH_TOKEN, "ref-old")
    auth, _, secrets = make_auth(
        token_response(access="acc-3", refresh="ref-new"), secrets=secrets
    )
    auth.refresh()
    assert secrets.get(spotify.REFRESH_TOKEN) == "ref-new"


def test_disconnect_wins_over_an_inflight_refresh():
    started, release, disconnected = threading.Event(), threading.Event(), threading.Event()
    secrets = FakeSecrets({spotify.ACCESS_TOKEN: "old-access", spotify.REFRESH_TOKEN: "old-refresh"})

    def transport(*args, **kwargs):
        started.set()
        assert release.wait(3)
        return token_response("new-access", "new-refresh")

    auth = SpotifyAuth(lambda: "client-123", secrets, transport=transport)
    def disconnect():
        auth.disconnect()
        disconnected.set()

    with ThreadPoolExecutor(max_workers=2) as pool:
        refreshing = pool.submit(auth.refresh)
        try:
            assert started.wait(3)
            disconnecting = pool.submit(disconnect)
            assert not disconnected.wait(.1)
        finally:
            release.set()
        refreshing.result(timeout=3)
        disconnecting.result(timeout=3)
    assert not auth.connected()
    assert secrets.get(spotify.ACCESS_TOKEN) is None
    assert secrets.get(spotify.REFRESH_TOKEN) is None


def test_refresh_skips_when_another_thread_already_replaced_the_token():
    secrets = FakeSecrets()
    secrets.set(spotify.ACCESS_TOKEN, "acc-fresh")
    secrets.set(spotify.REFRESH_TOKEN, "ref-1")
    auth, transport, secrets = make_auth(token_response("acc-3", "ref-3"), secrets=secrets)
    auth.refresh(stale_token="acc-stale")  # a concurrent refresh already rotated the tokens
    assert transport.calls == []
    assert secrets.get(spotify.REFRESH_TOKEN) == "ref-1"
    auth.refresh(stale_token="acc-fresh")
    assert [c["url"] for c in transport.calls] == [spotify.TOKEN_URL]
    assert secrets.get(spotify.ACCESS_TOKEN) == "acc-3"


def test_refresh_without_stored_token_raises():
    auth, _, _ = make_auth()
    with pytest.raises(NotConnectedError):
        auth.refresh()


def test_revoked_refresh_token_clears_session_for_reauthorization():
    secrets = FakeSecrets()
    secrets.set(spotify.ACCESS_TOKEN, "expired-access")
    secrets.set(spotify.REFRESH_TOKEN, "revoked-refresh")
    auth, _, secrets = make_auth(
        (400, {}, b'{"error":"invalid_grant"}'), secrets=secrets
    )

    with pytest.raises(NotConnectedError, match="reconnect"):
        auth.refresh()

    assert auth.connected() is False
    assert secrets.get(spotify.ACCESS_TOKEN) is None
    assert secrets.get(spotify.REFRESH_TOKEN) is None


# --- retry ladder (SPEC-01 2.5) ----------------------------------------------


def api_ok(payload=None):
    return (200, {}, json.dumps(payload or {"items": []}).encode())


def make_client(*responses):
    secrets = FakeSecrets()
    secrets.set(spotify.ACCESS_TOKEN, "acc")
    secrets.set(spotify.REFRESH_TOKEN, "ref")
    transport = FakeTransport(*responses)
    auth = SpotifyAuth(lambda: "client-123", secrets, transport=transport)
    sleeps = []
    client = SpotifyClient(auth, transport=transport, sleep=sleeps.append)
    return client, transport, sleeps


def test_get_success_sends_bearer():
    client, transport, _ = make_client(api_ok({"name": "playlist"}))
    assert client.get("/playlists/xyz") == {"name": "playlist"}
    assert transport.calls[0]["headers"]["Authorization"] == "Bearer acc"
    assert transport.calls[0]["url"].startswith("https://api.spotify.com/v1")


def test_401_forces_exactly_one_refresh_then_succeeds():
    client, transport, _ = make_client(
        (401, {}, b""),        # api call, attempt 0
        token_response("acc-fresh"),  # the forced refresh
        api_ok({"ok": 1}),     # retried api call
    )
    assert client.get("/me/playlists") == {"ok": 1}
    assert transport.calls[1]["url"] == spotify.TOKEN_URL
    assert transport.calls[2]["headers"]["Authorization"] == "Bearer acc-fresh"


def test_401_after_refresh_raises_not_loops():
    client, transport, _ = make_client(
        (401, {}, b""),
        token_response("acc-fresh"),
        (401, {}, b""),
    )
    with pytest.raises(SpotifyApiError) as info:
        client.get("/me/playlists")
    assert info.value.status_code == 401
    # exactly one token call: no refresh loop
    token_calls = [c for c in transport.calls if c["url"] == spotify.TOKEN_URL]
    assert len(token_calls) == 1


def test_429_sleeps_retry_after_plus_attempt():
    client, _, sleeps = make_client(
        (429, {"Retry-After": "3"}, b""),
        (429, {"Retry-After": "3"}, b""),
        api_ok(),
    )
    assert client.get("/x") == {"items": []}
    assert sleeps == [3, 4]  # Retry-After + attempt index


def test_429_exhausts_after_four_attempts():
    client, transport, sleeps = make_client(*[(429, {"Retry-After": "1"}, b"")] * 4)
    with pytest.raises(SpotifyApiError) as info:
        client.get("/x")
    assert info.value.status_code == 429
    assert len(transport.calls) == 4
    assert sleeps == [1, 2, 3]


def test_204_returns_empty_dict():
    client, _, _ = make_client((204, {}, b""))
    assert client.get("/x") == {}


def test_404_carries_actionable_message():
    client, _, _ = make_client((404, {}, b""))
    with pytest.raises(SpotifyApiError) as info:
        client.get("/playlists/private")
    assert info.value.status_code == 404
    assert "Connect your Spotify account" in str(info.value)


def test_404_track_does_not_talk_about_playlists():
    client, _, _ = make_client((404, {}, b""))
    with pytest.raises(SpotifyApiError) as info:
        client.get("/tracks/4uLU6hMCjMI75M1A2tKUQC")
    assert info.value.status_code == 404
    assert "laylist" not in str(info.value)


def test_404_editorial_playlist_names_the_real_cause():
    client, _, _ = make_client((404, {}, b""))
    with pytest.raises(SpotifyApiError) as info:
        client.get("/playlists/37i9dQZF1DWWo4kzWesMJm")
    assert info.value.status_code == 404
    assert "editorial" in str(info.value)


def test_500_preserves_status_code():
    client, _, _ = make_client((500, {}, b""))
    with pytest.raises(SpotifyApiError) as info:
        client.get("/x")
    assert info.value.status_code == 500


# --- shared streaming primitives + resolution ladder --------------------------------


def test_spotify_id_from_path_extracts_only_streaming_references():
    assert (
        spotify.spotify_id_from_path("spotify:track:4uLU6hMCjMI75M1A2tKUQC")
        == "4uLU6hMCjMI75M1A2tKUQC"
    )
    assert spotify.spotify_id_from_path("/Users/dj/track.aiff") is None
    assert spotify.spotify_id_from_path(None) is None
    assert spotify.spotify_id_from_path("spotify:track:") is None


def test_scrub_obfuscated_nulls_rekordbox_streaming_metadata():
    assert spotify.scrub_obfuscated("$A7:v1:gC6c4LVN1cg==:VlwFYF4A") is None
    assert spotify.scrub_obfuscated("") is None
    assert spotify.scrub_obfuscated(None) is None
    assert spotify.scrub_obfuscated("Freed From Desire") == "Freed From Desire"


def test_resolve_track_meta_uses_bounded_individual_requests():
    calls = []

    class FakeClient:
        def get(self, path):
            calls.append(path)
            assert path.startswith("/tracks/") and "?" not in path
            i = path.rsplit("/", 1)[1]
            return {"id": i, "name": f"T {i}", "artists": [{"name": "A"}, {"name": "B"}],
                    "album": {"images": [{"url": "https://i.scdn.co/image/small"}]},
                    "duration_ms": 111_000, "external_ids": {"barcode": "0000", "isrc": f"ISRC{i}"}}

    ids = [f"id{n}" for n in range(120)]
    meta = spotify.resolve_track_meta(ids, FakeClient())
    assert len(calls) == 50
    assert len(meta) == 50  # leftovers are retried by the caller
    assert meta["id0"] == {
        "title": "T id0",
        "artist": "A, B",
        "duration_ms": 111_000,
        "isrc": "ISRCid0",
        "cover_url": "https://i.scdn.co/image/small",
    }


def test_resolve_track_meta_oembed_without_session_title_only():
    urls = []

    def transport(url, data=None, headers=None, method="GET"):
        urls.append(url)
        return 200, {}, json.dumps({"title": "Beauty And A Beat"}).encode()

    meta = spotify.resolve_track_meta(["190jyVPH"], None, transport=transport)
    assert urls[0].endswith("/track/190jyVPH")
    assert meta == {"190jyVPH": {"title": "Beauty And A Beat", "artist": None}}


def test_resolve_track_meta_disconnected_client_falls_back_to_oembed():
    class Disconnected:
        def get(self, path):
            raise NotConnectedError("no session")

    def transport(url, data=None, headers=None, method="GET"):
        return 200, {}, b'{"title": "T"}'

    meta = spotify.resolve_track_meta(["x"], Disconnected(), transport=transport)
    assert meta == {"x": {"title": "T", "artist": None}}


def test_resolve_track_meta_oembed_caps_the_batch():
    def transport(url, data=None, headers=None, method="GET"):
        return 200, {}, b'{"title": "T"}'

    meta = spotify.resolve_track_meta(
        [f"i{n}" for n in range(60)], None, transport=transport
    )
    assert len(meta) == 50  # leftovers retry on the caller's next pass


def test_resolve_track_meta_offline_returns_partial_without_raising():
    def transport(url, data=None, headers=None, method="GET"):
        raise OSError("network unreachable")

    assert spotify.resolve_track_meta(["a", "b"], None, transport=transport) == {}


def test_resolve_track_meta_partial_api_failure_falls_back_to_oembed():
    calls = []

    class Flaky:
        def get(self, path):
            calls.append(path)
            if len(calls) > 1:
                raise SpotifyApiError(500, "boom")
            i = path.rsplit("/", 1)[1]
            return {"id": i, "name": i.upper(), "artists": []}

    def transport(url, data=None, headers=None, method="GET"):
        return 200, {}, b'{"title": "via-oembed"}'

    ids = [f"i{n}" for n in range(50)]  # the second individual request fails
    meta = spotify.resolve_track_meta(ids, Flaky(), transport=transport)
    assert meta["i0"]["title"] == "I0"  # resolved prefix kept
    assert meta["i49"] == {"title": "via-oembed", "artist": None}


def test_resolve_track_meta_skips_a_removed_id_and_keeps_resolving():
    class Catalogue:
        def get(self, path):
            i = path.rsplit("/", 1)[1]
            if i == "gone":
                raise SpotifyApiError(404, "Spotify resource not found")
            return {"id": i, "name": i.upper(), "artists": [{"name": "A"}]}

    fallback = []
    def transport(url, data=None, headers=None, method="GET"):
        fallback.append(url)
        return 404, {}, b""

    meta = spotify.resolve_track_meta(["a", "gone", "b"], Catalogue(), transport=transport)
    assert set(meta) == {"a", "b"}  # a deleted track no longer strands the ids after it
    assert fallback == [spotify._OEMBED_URL + "gone"]  # only the unknown id reaches the title-only fallback


def test_metadata_rate_limit_never_sleeps_and_retains_retry_guidance():
    transport = FakeTransport((429, {"Retry-After": "120"}, {}))
    auth = type("Auth", (), {"access_token": lambda self: "fixture"})()
    client = SpotifyClient(auth, transport=transport, sleep=lambda _: pytest.fail("metadata blocked on retry sleep"))
    fallback = lambda *a, **k: (200, {}, b'{"title":"Fallback"}')
    assert spotify.resolve_track_meta(["a", "b"], client, transport=fallback)["a"]["title"] == "Fallback"
    assert spotify.resolve_track_meta(["c"], client, transport=fallback)["c"]["title"] == "Fallback"
    assert len(transport.calls) == 1


@pytest.mark.parametrize("interrupt", ["disconnect", "retry", "expiration", "settings", "none"])
def test_callback_publishes_only_the_active_session(interrupt):
    started, release = threading.Event(), threading.Event()
    now = [0]
    client = ["client-123"]
    lock = threading.RLock()

    def exchange(*args, **kwargs):
        started.set()
        assert release.wait(5)
        return token_response()

    secrets = FakeSecrets()
    auth = SpotifyAuth(lambda: client[0], secrets, exchange, lambda: now[0], state_lock=lock)
    auth.begin_authorization()
    callback = {"code": "one", "state": auth._state}
    with ThreadPoolExecutor(max_workers=1) as pool:
        result = pool.submit(auth.handle_callback, callback)
        try:
            assert started.wait(3)
            assert lock.acquire(timeout=1), "Spotify I/O blocked the API"
            try:
                assert auth.authorization_status() == {"pending": True, "result": None}
                assert auth.handle_callback(callback)["error"] == "state_mismatch"
                if interrupt == "disconnect":
                    auth.disconnect()
                elif interrupt == "retry":
                    auth.begin_authorization()
                elif interrupt == "expiration":
                    now[0] += spotify.AUTHORIZATION_TIMEOUT_SECONDS
                elif interrupt == "settings":
                    client[0] = "different"
            finally:
                lock.release()
        finally:
            release.set()
        assert result.result(timeout=3)["ok"] == (interrupt == "none")
    assert auth.connected() == (interrupt == "none")
    assert auth.session_generation == int(interrupt in ("none", "disconnect"))
    assert auth.authorization_status()["pending"] == (interrupt == "retry")


def test_quota_stops_the_ladder_and_cools_down_other_requests(monkeypatch):
    now = [10.0]
    monkeypatch.setattr(spotify.time, "monotonic", lambda: now[0])
    client, transport, waits = make_client(
        (429, {"retry-after": "3600"}, b'{"error":{"reason":"QUOTA_EXCEEDED"}}'),
        api_ok({"name": "recovered"}),
    )
    for retry in (True, False, True):
        with pytest.raises(SpotifyApiError) as error:
            client.get("/playlists/example", retry=retry)
        assert error.value.error_code == "QUOTA_EXCEEDED"
    assert len(transport.calls) == 1 and not waits
    now[0] += 3600
    assert client.get("/playlists/example") == {"name": "recovered"}


def test_long_rate_limit_returns_immediately_and_malformed_header_uses_minimum():
    client, transport, waits = make_client(
        (429, {"Retry-After": "invalid"}, b"{"),
        (429, {"Retry-After": "600"}, b""),
    )
    for _ in range(2):
        with pytest.raises(SpotifyApiError) as error:
            client.get("/playlists/example")
        assert error.value.status_code == 429
    assert len(transport.calls) == 2 and waits == [1]


def test_exchange_without_refresh_token_never_mixes_two_accounts():
    auth, _, secrets = make_auth(token_response(refresh=None))
    secrets.set(spotify.ACCESS_TOKEN, "prior")
    secrets.set(spotify.REFRESH_TOKEN, "prior-refresh")
    auth.begin_authorization()
    assert not auth.handle_callback({"state": auth._state, "code": "fixture"})["ok"]
    assert secrets == {spotify.ACCESS_TOKEN: "prior", spotify.REFRESH_TOKEN: "prior-refresh"}
