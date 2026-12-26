"""Preview only known audio files and exact provider items, using no live media."""

import pytest
from demo.server import silent_file
from test_api import make_env, rb_row, seed_source

from syncbox import acquisition

HEADERS = {"Origin": "tauri://localhost"}


@pytest.fixture
def env(tmp_path):
    path = tmp_path / "demo.wav"
    silent_file(path)
    made = make_env(tmp_path, rows=[
        rb_row("local", resolved_path=str(path), file_path=str(path)),
        rb_row("stream", file_path="spotify:track:123", spotify_track_id="123"),
    ])
    yield made
    made.client.close()
    made.conn.close()


def test_preview_is_seekable_and_only_accepts_the_app(env):
    url = "/api/previews/local/collection/local"
    assert env.client.get(url).status_code == 403
    assert env.client.get(url, headers={"Origin": "http://localhost:9000"}).status_code == 403
    for origin in ("tauri://localhost", "http://localhost:5173"):
        response = env.client.get(url, headers={"Origin": origin, "Range": "bytes=0-3"})
        assert response.status_code == 206
        assert response.content == b"RIFF"
        assert response.headers["content-type"] == "audio/wav"
        assert response.headers["access-control-allow-origin"] == origin
        assert "no-store" in response.headers["cache-control"]
    assert env.client.head(url, headers=HEADERS).content == b""
    for ref in ("stream", "absent", "demo.wav"):
        assert env.client.get(f"/api/previews/local/collection/{ref}", headers=HEADERS).status_code == 404


def test_staged_preview_is_bound_to_the_row_and_requires_local_audio(env, tmp_path):
    path = tmp_path / "demo.wav"
    _, rows = seed_source(env.conn, [
        {"spotify_track_id": "one", "status": "ready", "staging_file_path": str(path)},
    ])
    url = f"/api/previews/local/library/{rows[0]['id']}"
    assert env.client.get(url, headers=HEADERS).content == path.read_bytes()
    env.conn.execute("UPDATE library_tracks SET status = 'missing'")
    assert env.client.get(url, headers=HEADERS).status_code == 404
    env.conn.execute("UPDATE library_tracks SET status = 'ready', staging_file_path = ?", (str(env.db_file),))
    assert env.client.get(url, headers=HEADERS).status_code == 404
    env.conn.execute("UPDATE library_tracks SET staging_file_path = ?", (str(path),))
    path.unlink()
    path.symlink_to(env.db_file)
    assert env.client.get(url, headers=HEADERS).status_code == 404


def test_deezer_uses_the_requested_item_only(env, monkeypatch):
    url = "https://cdnt-preview.dzcdn.net/stream/test"
    item = {"id": 123, "preview": url}

    def metadata(path):
        assert path == "/track/123"
        return item

    monkeypatch.setattr(acquisition, "_deezer_api_get", metadata)
    endpoint = "/api/previews/deezer/123"
    assert env.client.get(endpoint).json() == {"url": url}
    item["id"] = 456
    assert env.client.get(endpoint).status_code == 404
    item["id"] = 123
    for invalid in (None, "https://example.org/preview", "http://cdn.dzcdn.net/example"):
        item["preview"] = invalid
        assert env.client.get(endpoint).status_code == 404
