"""Tests for optional Deezer acquisition without installing streamrip."""

import hashlib
import io
import json
import sqlite3
import ssl
import stat
import subprocess
import sys
import threading
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import pytest
from starlette.testclient import TestClient

from syncbox import (
    acquisition,
    api,
    appdb,
    events_service,
    repos,
)
from syncbox.safety.process_guard import MutationBlockedError
from syncbox.secrets import SecretsStore

PLAYLIST_ID = "B" * 22
SECRET_SENTINEL = "a" * 96
ISRC = "USQX91300105"


class FakeCache:
    def __init__(self, rows=()):
        self.rows = list(rows)

    def get(self, storage_root):
        return self.rows

    def invalidate(self):
        pass


@pytest.fixture(autouse=True)
def packaged_manifest(tmp_path_factory, monkeypatch):
    """What packaging the add-on writes beside acquisition.py."""
    beside = tmp_path_factory.mktemp("packaged")
    name = acquisition.COMPONENT_NAME
    archive = f"{name}-1.2.3-macos-arm64.zip"
    (beside / "optional_component.json").write_text(json.dumps({
        "schema": 1, "component": name, "component_version": "1.2.3",
        "platform": "macos", "architecture": "arm64", "archive": archive,
        "root": name, "executable": name, "size": 1, "sha256": "0" * 64,
        "download_url": f"https://github.com/Adridot/syncbox/releases/download/v1.2.3/{archive}",
        "streamrip_version": acquisition.STREAMRIP_VERSION,
        "streamrip_commit": acquisition.STREAMRIP_COMMIT,
    }))
    monkeypatch.setattr(acquisition, "__file__", str(beside / "acquisition.py"))


def _install_marker(data_dir):
    executable = acquisition.component_executable(data_dir)
    executable.parent.mkdir(parents=True, exist_ok=True)
    executable.write_text("#!/bin/sh\n", encoding="utf-8")
    executable.chmod(0o755)
    acquisition.component_root(data_dir).mkdir(parents=True, exist_ok=True)
    manifest = acquisition._component_manifest()
    marker = {
        "component_version": manifest["component_version"],
        "sha256": manifest["sha256"],
        "streamrip_version": acquisition.STREAMRIP_VERSION,
        "streamrip_commit": acquisition.STREAMRIP_COMMIT,
    }
    (acquisition.component_root(data_dir) / "syncbox-component.json").write_text(
        json.dumps(marker), encoding="utf-8"
    )


def _done(payload, code=0):
    return subprocess.CompletedProcess([], code, json.dumps(payload).encode(), b"")


def make_env(tmp_path, *, rows=(), runner=None, installer=None):
    conn = appdb.open_app_db(tmp_path / "syncbox.db")
    storage = tmp_path / "storage"
    storage.mkdir()
    db_file = tmp_path / "master.db"
    db_file.write_bytes(b"fake")
    secrets = SecretsStore(tmp_path)

    def wanted(*args, cancelled, **options):
        # the real one asks as it runs: a job that nothing changed goes on
        assert not cancelled()
        return runner(*args, cancelled=cancelled, **options)

    deps = api.Deps(
        conn,
        cache=FakeCache(rows),
        app_db_path=tmp_path / "syncbox.db",
        data_dir=tmp_path,
        secrets=secrets,
        acquisition_runner=runner and wanted,
        acquisition_installer=installer,
    )
    deps.settings.update(
        {
            "rekordbox_db_path": str(db_file),
            "storage_root": str(storage),
        }
    )
    app = api.build_app(deps)
    return SimpleNamespace(
        conn=conn,
        deps=deps,
        secrets=secrets,
        client=TestClient(app, base_url="http://127.0.0.1"),
        storage=storage,
    )


def seed_library_missing(conn):
    source = repos.add_source(conn, PLAYLIST_ID, name="PL")
    repos.replace_source_tracks(
        conn,
        source["id"],
        [
            {
                "spotify_track_id": "t1",
                "title": "Instant Crush",
                "artist": "Daft Punk",
                "isrc": ISRC,
                "status": "missing",
            }
        ],
    )
    return repos.list_source_tracks(conn, source["id"])[0]


def seed_event_missing(conn):
    event = conn.execute(
        "INSERT INTO events (name, slug, default_tag) VALUES ('Event', 'event', 'Event')"
    )
    track = conn.execute(
        "INSERT INTO event_tracks (event_id, title, artist, isrc, status) "
        "VALUES (?, 'Instant Crush', 'Daft Punk', ?, 'missing')",
        (event.lastrowid, ISRC),
    )
    return track.lastrowid


def test_deezer_arl_is_secret_not_setting_or_export(tmp_path):
    env = make_env(tmp_path)
    assert env.client.get("/api/acquisition/deezer").json()["has_arl"] is False

    bad = env.client.put("/api/acquisition/deezer/arl", json={"arl": "not-a-token"})
    assert bad.status_code == 400

    saved = env.client.put("/api/acquisition/deezer/arl", json={"arl": SECRET_SENTINEL})
    assert saved.status_code == 200
    assert saved.json()["has_arl"] is True
    assert SECRET_SENTINEL not in saved.text
    assert env.secrets.get(acquisition.DEEZER_ARL_SECRET) == SECRET_SENTINEL

    export_path = tmp_path / "settings.json"
    env.client.post("/api/settings/export", json={"path": str(export_path)})
    exported = json.loads(export_path.read_text(encoding="utf-8"))
    assert SECRET_SENTINEL not in json.dumps(exported)
    assert "deezer_arl" not in exported["settings"]

    deleted = env.client.delete("/api/acquisition/deezer/arl")
    assert deleted.json()["has_arl"] is False


def test_component_install_requires_explicit_enablement(tmp_path):
    calls = []

    def installer(data_dir):
        calls.append(data_dir)
        _install_marker(data_dir)
        return acquisition.component_status(data_dir)

    env = make_env(tmp_path, installer=installer)
    blocked = env.client.post("/api/acquisition/component/install")
    assert blocked.status_code == 400

    env.deps.settings.update({"deezer_acquisition_enabled": True})
    installed = env.client.post("/api/acquisition/component/install")
    assert installed.status_code == 200
    assert installed.json()["component"]["installed"] is True
    assert calls == [tmp_path]


def test_an_add_on_damaged_or_left_by_another_version_can_be_installed_again(tmp_path):
    _install_marker(tmp_path)
    assert acquisition.component_status(tmp_path)["installed"] is True
    marker = acquisition._marker_path(tmp_path)
    older = json.dumps({**json.loads(marker.read_text()), "component_version": "0.0.1"})
    for content in (older, "{"):
        marker.write_text(content)
        status = acquisition.component_status(tmp_path)
        assert status["installed"] is False
        assert status["size"] > 0  # what the settings offer to download


def _component_archive(tmp_path):
    archive = tmp_path / "component.zip"
    info = zipfile.ZipInfo(f"{acquisition.COMPONENT_NAME}/{acquisition.COMPONENT_NAME}")
    info.create_system = 3
    info.external_attr = (stat.S_IFREG | 0o755) << 16
    with zipfile.ZipFile(archive, "w") as bundle:
        bundle.writestr(info, b"#!/bin/sh\n")
    return archive


def _test_manifest(archive):
    return {
        "schema": 1,
        "component": acquisition.COMPONENT_NAME,
        "component_version": "0.2.2",
        "platform": "macos",
        "architecture": "arm64",
        "archive": "component.zip",
        "root": acquisition.COMPONENT_NAME,
        "executable": acquisition.COMPONENT_NAME,
        "size": archive.stat().st_size,
        "sha256": hashlib.sha256(archive.read_bytes()).hexdigest(),
        "download_url": "https://example.invalid/component.zip",
        "streamrip_version": acquisition.STREAMRIP_VERSION,
        "streamrip_commit": acquisition.STREAMRIP_COMMIT,
    }


def test_component_archive_is_verified_checked_and_installed_atomically(
    tmp_path, monkeypatch
):
    archive = _component_archive(tmp_path)
    manifest = _test_manifest(archive)
    monkeypatch.setattr(acquisition, "_component_manifest", lambda: manifest)
    monkeypatch.setenv(acquisition.COMPONENT_ARCHIVE_ENV, str(archive))

    completed = SimpleNamespace(
        stdout=json.dumps(
            {
                "result": "CHECK_PASSED",
                "streamrip_version": acquisition.STREAMRIP_VERSION,
                "streamrip_commit": acquisition.STREAMRIP_COMMIT,
                "artwork": "jpeg_ready",
                "cryptography": "aes_blowfish_ready",
            }
        )
    )
    calls = []

    def runner(command, **kwargs):
        calls.append(command)
        return completed

    status = acquisition.install_component(tmp_path / "data", runner=runner)

    assert status["installed"] is True
    assert len(calls) == 1
    assert Path(calls[0][0]).name == acquisition.COMPONENT_NAME
    assert calls[0][1:] == ["--check"]
    assert (
        stat.S_IMODE(acquisition._marker_path(tmp_path / "data").stat().st_mode)
        == 0o600
    )
    assert not list((tmp_path / "data").rglob("component-*.zip"))


def test_component_archive_hash_mismatch_is_rejected_before_execution(
    tmp_path, monkeypatch
):
    archive = _component_archive(tmp_path)
    manifest = {**_test_manifest(archive), "sha256": "0" * 64}
    monkeypatch.setattr(acquisition, "_component_manifest", lambda: manifest)
    monkeypatch.setenv(acquisition.COMPONENT_ARCHIVE_ENV, str(archive))

    try:
        acquisition.install_component(
            tmp_path / "data",
            runner=lambda *args, **kwargs: (_ for _ in ()).throw(
                AssertionError("unverified component must not execute")
            ),
        )
    except RuntimeError as error:
        assert str(error) == "optional component archive integrity check failed"
    else:
        raise AssertionError("tampered component archive was accepted")


@pytest.mark.parametrize(
    "name",
    (
        "/tmp/escape",
        f"{acquisition.COMPONENT_NAME}/../escape",
        f"{acquisition.COMPONENT_NAME}\\escape",
        "wrong-root/executable",
    ),
)
def test_component_archive_rejects_unsafe_paths(tmp_path, name):
    archive = tmp_path / "unsafe.zip"
    with zipfile.ZipFile(archive, "w") as bundle:
        bundle.writestr(name, b"payload")

    with pytest.raises(RuntimeError, match="archive (path|root) is invalid"):
        acquisition._safe_extract(
            archive,
            tmp_path / "stage",
            {"root": acquisition.COMPONENT_NAME},
        )


def test_component_archive_rejects_escaping_symlink(tmp_path):
    archive = tmp_path / "symlink.zip"
    item = zipfile.ZipInfo(f"{acquisition.COMPONENT_NAME}/escape")
    item.create_system = 3
    item.external_attr = (stat.S_IFLNK | 0o777) << 16
    with zipfile.ZipFile(archive, "w") as bundle:
        bundle.writestr(item, b"../../escape")

    with pytest.raises(RuntimeError, match="symlink escapes"):
        acquisition._safe_extract(
            archive,
            tmp_path / "stage",
            {"root": acquisition.COMPONENT_NAME},
        )


def test_component_download_uses_verified_tls_and_exact_bytes(tmp_path, monkeypatch):
    payload = b"component archive"
    manifest = {
        "download_url": "https://github.com/Adridot/syncbox/releases/download/v0.2.2/component.zip",
        "size": len(payload),
        "sha256": hashlib.sha256(payload).hexdigest(),
        "component_version": "0.2.2",
    }
    captured = {}

    def urlopen(request, **kwargs):
        captured["request"] = request
        captured.update(kwargs)
        return io.BytesIO(payload)

    monkeypatch.delenv(acquisition.COMPONENT_ARCHIVE_ENV, raising=False)
    monkeypatch.setattr(acquisition.urllib.request, "urlopen", urlopen)
    destination = io.BytesIO()

    acquisition._copy_component_archive(manifest, destination)

    assert destination.getvalue() == payload
    assert captured["request"].full_url == manifest["download_url"]
    assert captured["context"].verify_mode == ssl.CERT_REQUIRED
    assert captured["context"].check_hostname is True


def test_download_secret_uses_only_one_shot_file_not_process_arguments(tmp_path):
    _install_marker(tmp_path)
    output_dir = tmp_path / "downloads"
    credential_paths = []

    def runner(command, **kwargs):
        assert SECRET_SENTINEL not in " ".join(command)
        credential = command[command.index("--credential-file") + 1]
        credential_paths.append(credential)
        credential_path = Path(credential)
        assert stat.S_IMODE(credential_path.stat().st_mode) == 0o600
        assert credential_path.read_text() == SECRET_SENTINEL
        output = output_dir / "download.mp3"
        output.write_bytes(b"audio")
        return _done({"result": "FULL_TRACK_DOWNLOADED", "output_filename": output.name})

    result = acquisition.run_deezer_download(
        tmp_path, SECRET_SENTINEL, ISRC, output_dir, runner=runner
    )

    assert result["result"] == "FULL_TRACK_DOWNLOADED"
    assert all(not Path(path).exists() for path in credential_paths)


def test_concurrent_downloads_keep_credentials_and_outputs_job_local(tmp_path):
    _install_marker(tmp_path)
    barrier = threading.Barrier(2)
    calls = {}

    def runner(command, **kwargs):
        isrc = command[command.index("--isrc") + 1]
        credential = Path(command[command.index("--credential-file") + 1])
        output_dir = Path(command[command.index("--output-dir") + 1])
        calls[isrc] = (credential, output_dir)
        barrier.wait(timeout=2)
        output = output_dir / f"{isrc}.mp3"
        output.write_bytes(isrc.encode())
        return _done({"result": "FULL_TRACK_DOWNLOADED", "output_filename": output.name})

    jobs = [("USQX91300105", tmp_path / "job-1"), ("GBUM71029604", tmp_path / "job-2")]
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(
            pool.map(
                lambda job: acquisition.run_deezer_download(
                    tmp_path, SECRET_SENTINEL, job[0], job[1], runner=runner
                ),
                jobs,
            )
        )

    assert {Path(result["output_path"]).parent for result in results} == {
        output_dir for _, output_dir in jobs
    }
    assert all(not credential.exists() for credential, _ in calls.values())


def test_download_rejects_directory_as_output(tmp_path):
    _install_marker(tmp_path)
    output_dir = tmp_path / "downloads"

    def runner(command, **kwargs):
        nested = output_dir / "nested"
        nested.mkdir()
        return _done({"result": "FULL_TRACK_DOWNLOADED", "output_filename": nested.name})

    with pytest.raises(RuntimeError, match="not a regular file"):
        acquisition.run_deezer_download(
            tmp_path, SECRET_SENTINEL, ISRC, output_dir, runner=runner
        )


def test_publish_download_rejects_symbolic_links(tmp_path):
    source = tmp_path / "source.flac"
    source.write_bytes(b"audio")
    source_link = tmp_path / "source-link.flac"
    source_link.symlink_to(source)
    destination = tmp_path / "destination"

    with pytest.raises(ValueError, match="output is a symbolic link"):
        acquisition.publish_download(source_link, destination)

    destination.mkdir()
    destination_link = tmp_path / "destination-link"
    destination_link.symlink_to(destination, target_is_directory=True)
    with pytest.raises(ValueError, match="destination is a symbolic link"):
        acquisition.publish_download(source, destination_link)


def test_event_download_destination_cannot_escape_managed_storage(tmp_path):
    env = make_env(tmp_path)
    event = env.conn.execute(
        "INSERT INTO events (name, slug, default_tag, staging_dir) "
        "VALUES ('Event', 'event', 'Event', ?)",
        (str(tmp_path / "outside"),),
    )
    track = env.conn.execute(
        "INSERT INTO event_tracks (event_id, title, status) "
        "VALUES (?, 'Track', 'missing')",
        (event.lastrowid,),
    )

    # The slug-equality rule subsumes the old escape check: a staging_dir
    # outside <storage>/_syncbox/events/<slug> is refused either way.
    with pytest.raises(ValueError, match="does not match event"):
        api._acquisition_entry(
            env.deps, "event", str(track.lastrowid), require_isrc=False
        )


def test_acquisition_job_transitions_are_bounded_and_idempotent(tmp_path):
    env = make_env(tmp_path)
    cursor = env.conn.execute(
        "INSERT INTO acquisition_jobs (scope, ref, status) VALUES ('library', '1', 'queued')"
    )
    job_id = cursor.lastrowid

    assert api._update_job(env.conn, job_id, status="running")["status"] == "running"
    assert api._update_job(env.conn, job_id, status="running")["status"] == "running"
    assert (
        api._update_job(env.conn, job_id, status="downloaded")["status"] == "downloaded"
    )
    with pytest.raises(ValueError, match="invalid acquisition job transition"):
        api._update_job(env.conn, job_id, status="running")


def test_library_acquisition_job_downloads_to_staging(tmp_path):
    track = None

    def runner(data_dir, arl, isrc, output_dir, **_):
        assert arl == SECRET_SENTINEL
        assert isrc == ISRC
        output = output_dir / "download.mp3"
        output.write_bytes(b"audio")
        return {"result": "FULL_TRACK_DOWNLOADED", "output_path": str(output)}

    env = make_env(tmp_path, runner=runner)
    _install_marker(tmp_path)
    env.deps.settings.update({"deezer_acquisition_enabled": True})
    env.secrets.set(acquisition.DEEZER_ARL_SECRET, SECRET_SENTINEL)
    track = seed_library_missing(env.conn)

    response = env.client.post(
        "/api/acquisition/jobs", json={"scope": "library", "row_id": track["id"]}
    )

    assert response.status_code == 200
    job = response.json()
    assert job["status"] == "downloaded"
    assert job["output_path"].endswith("download.mp3")
    assert Path(job["output_path"]).parent == env.storage / "rekordbox" / "Collection"
    updated = repos.get_track(env.conn, track["id"])
    assert updated["status"] == "ready"
    assert updated["staging_file_path"] == job["output_path"]


def test_a_recording_is_downloaded_once_for_every_playlist_it_is_in(tmp_path):
    downloads = []

    def runner(data_dir, arl, isrc, output_dir, **_):
        downloads.append(isrc)
        output = output_dir / "download.mp3"
        output.write_bytes(b"audio")
        return {"output_path": str(output), "quality": 0}

    env = make_env(tmp_path, runner=runner)
    _install_marker(tmp_path)
    env.deps.settings.update({"deezer_acquisition_enabled": True})
    env.secrets.set(acquisition.DEEZER_ARL_SECRET, SECRET_SENTINEL)
    first = seed_library_missing(env.conn)
    other = repos.add_source(env.conn, "C" * 22, name="Other")
    repos.replace_source_tracks(
        env.conn, other["id"], [{**first, "isrc": "us-qx9-13-00105"}]
    )
    second = repos.list_source_tracks(env.conn, other["id"])[0]

    jobs = [
        env.client.post(
            "/api/acquisition/jobs", json={"scope": "library", "row_id": row["id"]}
        ).json()
        for row in (first, second)
    ]

    assert downloads == [ISRC]
    assert jobs[0]["output_path"] == jobs[1]["output_path"]
    # the 128 kbps warning belongs to the file, so to both tracks
    assert [(job["status"], job["quality"]) for job in jobs] == [("downloaded", 0)] * 2
    assert repos.get_track(env.conn, second["id"])["status"] == "ready"


def test_collection_relink_block_keeps_downloaded_file(tmp_path, monkeypatch):
    def runner(data_dir, arl, isrc, output_dir, **_):
        output = output_dir / "download.mp3"
        output.write_bytes(b"audio")
        return {"result": "FULL_TRACK_DOWNLOADED", "output_path": str(output)}

    env = make_env(
        tmp_path,
        rows=[
            {
                "content_id": "42",
                "title": "Instant Crush",
                "artist": "Daft Punk",
                "isrc": ISRC,
                "file_missing": True,
                "file_path": "/missing.mp3",
            }
        ],
        runner=runner,
    )
    _install_marker(tmp_path)
    env.deps.settings.update({"deezer_acquisition_enabled": True})
    env.secrets.set(acquisition.DEEZER_ARL_SECRET, SECRET_SENTINEL)
    monkeypatch.setattr(
        api.missing_service,
        "relink_collection_file",
        lambda *args, **kwargs: (_ for _ in ()).throw(MutationBlockedError()),
    )

    response = env.client.post(
        "/api/acquisition/jobs",
        json={
            "scope": "collection",
            "content_id": "42",
            "relink": True,
            "anlz_consent": True,
        },
    )

    assert response.status_code == 200
    job = response.json()
    assert job["status"] == "relink_blocked"
    assert job["error"] == "rekordbox_open"
    assert job["output_path"].endswith("download.mp3")


def test_acquisition_failure_is_a_job_not_500(tmp_path):
    env = make_env(
        tmp_path,
        runner=lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("boom")),
    )
    _install_marker(tmp_path)
    env.deps.settings.update({"deezer_acquisition_enabled": True})
    env.secrets.set(acquisition.DEEZER_ARL_SECRET, SECRET_SENTINEL)
    track = seed_library_missing(env.conn)

    response = env.client.post(
        "/api/acquisition/jobs", json={"scope": "library", "row_id": track["id"]}
    )

    assert response.status_code == 200
    assert response.json()["status"] == "failed"
    assert response.json()["error"] == "boom"
    assert repos.get_track(env.conn, track["id"])["status"] == "acquisition_failed"


def test_event_acquisition_failure_remains_visible_for_recovery(tmp_path):
    env = make_env(
        tmp_path,
        runner=lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("boom")),
    )
    _install_marker(tmp_path)
    env.deps.settings.update({"deezer_acquisition_enabled": True})
    env.secrets.set(acquisition.DEEZER_ARL_SECRET, SECRET_SENTINEL)
    track_id = seed_event_missing(env.conn)

    response = env.client.post(
        "/api/acquisition/jobs", json={"scope": "event", "row_id": track_id}
    )

    row = env.conn.execute(
        "SELECT status FROM event_tracks WHERE id = ?", (track_id,)
    ).fetchone()
    assert response.status_code == 200
    assert response.json()["status"] == "failed"
    assert row["status"] == "acquisition_failed"


def test_download_failure_surfaces_component_reason(tmp_path):
    _install_marker(tmp_path)

    def runner(command, **kwargs):
        return _done({"result": "FAILED", "reason": "streamrip_NonStreamableError"}, code=1)

    with pytest.raises(RuntimeError, match="streamrip_NonStreamableError"):
        acquisition.run_deezer_download(
            tmp_path, SECRET_SENTINEL, ISRC, tmp_path / "downloads", runner=runner
        )


def test_deezer_search_endpoint_maps_public_api_fields(tmp_path, monkeypatch):
    env = make_env(tmp_path)
    env.deps.settings.update({"deezer_acquisition_enabled": True})
    monkeypatch.setattr(
        acquisition,
        "_deezer_api_get",
        lambda path, params=None: {
            "data": [
                {
                    "id": 3129569,
                    "title": "Kingston Town",
                    "duration": 226,
                    "preview": "https://cdn-preview.example/kt.mp3",
                    "artist": {"name": "UB40"},
                    "album": {
                        "title": "Labour of Love II",
                        "cover_medium": "https://img.example/kt.jpg",
                    },
                }
            ]
        },
    )

    response = env.client.get(
        "/api/acquisition/deezer/search", params={"q": "ub40 kingston"}
    )

    assert response.status_code == 200
    [result] = response.json()["results"]
    assert result == {
        "id": 3129569,
        "title": "Kingston Town",
        "artist": "UB40",
        "album": "Labour of Love II",
        "duration": 226,
        "preview_url": "https://cdn-preview.example/kt.mp3",
        "cover_url": "https://img.example/kt.jpg",
    }


def test_deezer_search_requires_enablement_and_query(tmp_path):
    env = make_env(tmp_path)
    assert (
        env.client.get("/api/acquisition/deezer/search", params={"q": "x"}).status_code
        == 400
    )
    env.deps.settings.update({"deezer_acquisition_enabled": True})
    assert env.client.get("/api/acquisition/deezer/search").status_code == 400


def test_manual_deezer_pick_downloads_the_chosen_recording(tmp_path):
    seen = {}

    def runner(data_dir, arl, isrc, output_dir, track_id=None, **_):
        seen["isrc"] = isrc
        seen["track_id"] = track_id
        output = Path(output_dir) / "manual.mp3"
        output.write_bytes(b"audio")
        return {"result": "FULL_TRACK_DOWNLOADED", "output_path": str(output)}

    env = make_env(tmp_path, runner=runner)
    _install_marker(tmp_path)
    env.deps.settings.update({"deezer_acquisition_enabled": True})
    env.secrets.set(acquisition.DEEZER_ARL_SECRET, SECRET_SENTINEL)

    # the row has NO usable ISRC: only the manual pick makes it downloadable
    source = repos.add_source(env.conn, PLAYLIST_ID, name="PL")
    repos.replace_source_tracks(
        env.conn,
        source["id"],
        [
            {
                "spotify_track_id": "t9",
                "title": "Final Song",
                "artist": "MO",
                "isrc": None,
                "status": "missing",
            }
        ],
    )
    track = repos.list_source_tracks(env.conn, source["id"])[0]

    response = env.client.post(
        "/api/acquisition/jobs",
        json={"scope": "library", "row_id": track["id"], "deezer_track_id": 124604316},
    )

    assert response.status_code == 200
    job = response.json()
    assert job["status"] == "downloaded"
    assert seen["track_id"] == 124604316
    assert seen["isrc"] is None
    assert repos.get_track(env.conn, track["id"])["status"] == "ready"


def test_collection_relink_asks_consent_before_downloading(tmp_path):
    downloads = []

    def runner(data_dir, arl, isrc, output_dir, **_):
        downloads.append(isrc)
        raise AssertionError("no download may happen before ANLZ consent")

    env = make_env(
        tmp_path,
        rows=[
            {
                "content_id": "42",
                "title": "Instant Crush",
                "artist": "Daft Punk",
                "isrc": ISRC,
                "file_missing": True,
                "file_path": "/missing.mp3",
            }
        ],
        runner=runner,
    )
    _install_marker(tmp_path)
    env.deps.settings.update({"deezer_acquisition_enabled": True})
    env.secrets.set(acquisition.DEEZER_ARL_SECRET, SECRET_SENTINEL)

    response = env.client.post(
        "/api/acquisition/jobs",
        json={"scope": "collection", "content_id": "42", "relink": True},
    )

    assert response.status_code == 428
    assert downloads == []


def test_event_download_is_owned_by_the_event_and_job_cascades(tmp_path):
    def runner(data_dir, arl, isrc, output_dir, **_):
        output = Path(output_dir) / "event.mp3"
        output.write_bytes(b"audio")
        return {"result": "FULL_TRACK_DOWNLOADED", "output_path": str(output)}

    env = make_env(tmp_path, runner=runner)
    _install_marker(tmp_path)
    env.deps.settings.update({"deezer_acquisition_enabled": True})
    env.secrets.set(acquisition.DEEZER_ARL_SECRET, SECRET_SENTINEL)
    event = events_service.create_event(env.conn, env.storage, "Night Set", manual=True)
    track = events_service.add_track(
        env.conn,
        event,
        title="Instant Crush",
        artist="Daft Punk",
    )
    env.conn.execute(
        "UPDATE event_tracks SET isrc = ?, status = 'missing' WHERE id = ?",
        (ISRC, track["id"]),
    )

    job = env.client.post(
        "/api/acquisition/jobs", json={"scope": "event", "row_id": track["id"]}
    ).json()

    assert Path(job["output_path"]).parent == Path(event["staging_dir"]) / "audio"
    linked = env.conn.execute(
        "SELECT event_id, event_track_id FROM acquisition_jobs WHERE id = ?",
        (job["id"],),
    ).fetchone()
    assert tuple(linked) == (event["id"], track["id"])
    env.conn.execute("DELETE FROM events WHERE id = ?", (event["id"],))
    assert (
        env.conn.execute(
            "SELECT 1 FROM acquisition_jobs WHERE id = ?", (job["id"],)
        ).fetchone()
        is None
    )


def test_persistent_worker_resumes_a_queued_job_without_the_ui(tmp_path):
    finished = threading.Event()

    def runner(data_dir, arl, isrc, output_dir, **_):
        output = Path(output_dir) / "queued.mp3"
        output.write_bytes(b"audio")
        finished.set()
        return {"result": "FULL_TRACK_DOWNLOADED", "output_path": str(output)}

    env = make_env(tmp_path, runner=runner)
    _install_marker(tmp_path)
    env.deps.settings.update({"deezer_acquisition_enabled": True})
    env.secrets.set(acquisition.DEEZER_ARL_SECRET, SECRET_SENTINEL)
    track = seed_library_missing(env.conn)
    queued = env.client.post(
        "/api/acquisition/jobs",
        json={"scope": "library", "row_id": track["id"], "enqueue": True},
    )
    assert queued.status_code == 202
    assert queued.json()["status"] == "queued"

    worker = api.AcquisitionWorker(env.deps)
    worker.start()
    assert finished.wait(2)
    assert worker.stop()

    job = api._job_row(env.conn, queued.json()["id"])
    assert job["status"] == "downloaded"
    assert Path(job["output_path"]).parent == env.storage / "rekordbox" / "Collection"


# --- PR #31 review regression tests --------------------------------------------------


def _enable_acquisition(env, tmp_path):
    _install_marker(tmp_path)
    env.deps.settings.update({"deezer_acquisition_enabled": True})
    env.secrets.set(acquisition.DEEZER_ARL_SECRET, SECRET_SENTINEL)


def _seed_missing_library_tracks(conn, count: int) -> list[dict]:
    source = repos.add_source(conn, PLAYLIST_ID, name="PL")
    repos.replace_source_tracks(
        conn,
        source["id"],
        [
            {
                "spotify_track_id": f"t{index}",
                "title": f"Track {index}",
                "artist": "Artist",
                "isrc": f"USQX913001{index:02d}",
                "status": "missing",
            }
            for index in range(count)
        ],
    )
    return repos.list_source_tracks(conn, source["id"])


def _wait_for(predicate, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.02)
    raise AssertionError("condition not met within the timeout")


def test_two_workers_on_two_connections_never_run_the_same_job(tmp_path):
    """Review P1: an atomically claimed FIFO never hands one job to two workers."""
    executions = []
    guard = threading.Lock()

    def runner(data_dir, arl, isrc, output_dir, **_):
        with guard:
            executions.append(Path(output_dir).name)
        time.sleep(0.05)
        output = Path(output_dir) / "track.mp3"
        output.write_bytes(b"audio-" + Path(output_dir).name.encode())
        return {"result": "FULL_TRACK_DOWNLOADED", "output_path": str(output)}

    env = make_env(tmp_path, runner=runner)
    _enable_acquisition(env, tmp_path)
    tracks = _seed_missing_library_tracks(env.conn, 3)

    # Both workers run BEFORE the batch lands (in production a second worker
    # cannot even exist — the port bind in __main__ is the lock; this test
    # proves the claim itself never double-assigns under raw concurrency).
    first = api.AcquisitionWorker(env.deps)
    second = api.AcquisitionWorker(env.deps)
    first.start()
    second.start()
    try:
        queued = env.client.post(
            "/api/acquisition/jobs/batch",
            json={
                "items": [
                    {"scope": "library", "row_id": track["id"]} for track in tracks
                ]
            },
        )
        assert queued.status_code == 202
        job_ids = [job["id"] for job in queued.json()["jobs"]]
        assert len(job_ids) == 3
        _wait_for(
            lambda: all(
                row["status"] == "downloaded"
                for row in env.conn.execute(
                    "SELECT status FROM acquisition_jobs"
                ).fetchall()
            )
        )
    finally:
        assert first.stop()
        assert second.stop()

    # Every job ran EXACTLY once and carries the claim of a known instance.
    assert sorted(executions) == [f"job-{job_id}" for job_id in sorted(job_ids)]
    rows = env.conn.execute(
        "SELECT claimed_by, phase, published_path, published_sha256, output_path "
        "FROM acquisition_jobs ORDER BY id"
    ).fetchall()
    claimants = {row["claimed_by"] for row in rows}
    assert None not in claimants
    assert claimants <= {first.instance_id, second.instance_id}
    # The durable publication state was persisted for each job.
    for row in rows:
        assert row["phase"] == "published"
        assert row["published_path"] == row["output_path"]
        assert row["published_sha256"] == hashlib.sha256(
            Path(row["output_path"]).read_bytes()
        ).hexdigest()


def test_single_worker_preserves_fifo_order(tmp_path):
    """Review P1: claims come strictly in job-id order."""
    executions = []

    def runner(data_dir, arl, isrc, output_dir, **_):
        executions.append(Path(output_dir).name)
        output = Path(output_dir) / "track.mp3"
        output.write_bytes(b"audio")
        return {"result": "FULL_TRACK_DOWNLOADED", "output_path": str(output)}

    env = make_env(tmp_path, runner=runner)
    _enable_acquisition(env, tmp_path)
    tracks = _seed_missing_library_tracks(env.conn, 3)
    queued = env.client.post(
        "/api/acquisition/jobs/batch",
        json={
            "items": [{"scope": "library", "row_id": track["id"]} for track in tracks]
        },
    )
    job_ids = [job["id"] for job in queued.json()["jobs"]]

    worker = api.AcquisitionWorker(env.deps)
    worker.start()
    try:
        _wait_for(
            lambda: all(
                row["status"] == "downloaded"
                for row in env.conn.execute(
                    "SELECT status FROM acquisition_jobs"
                ).fetchall()
            )
        )
    finally:
        assert worker.stop()

    assert executions == [f"job-{job_id}" for job_id in sorted(job_ids)]


def test_symlinked_acquisition_parent_never_touches_link_target(tmp_path):
    """Review P1: <storage>/_syncbox/acquisition symlinked to /victim must not
    let any workspace cleanup traverse the link."""

    def runner(*args, **kwargs):
        raise AssertionError("no download may start on an unsafe workspace")

    env = make_env(tmp_path, runner=runner)
    _enable_acquisition(env, tmp_path)
    track = seed_library_missing(env.conn)

    victim = tmp_path / "victim"
    (victim / "job-1").mkdir(parents=True)
    precious = victim / "job-1" / "precious.txt"
    precious.write_bytes(b"keep me")
    sync_dir = env.storage / "_syncbox"
    sync_dir.mkdir(exist_ok=True)
    (sync_dir / "acquisition").symlink_to(victim, target_is_directory=True)

    job = env.client.post(
        "/api/acquisition/jobs", json={"scope": "library", "row_id": track["id"]}
    ).json()

    assert job["status"] == "failed"
    assert "symbolic links" in job["error"]
    assert precious.read_bytes() == b"keep me"
    assert (victim / "job-1").is_dir()


def _seed_published_job(env, *, ref, library_track_id, content=b"published audio"):
    destination_dir = env.storage / "rekordbox" / "Collection"
    destination_dir.mkdir(parents=True, exist_ok=True)
    published = destination_dir / "crush.mp3"
    published.write_bytes(content)
    digest = hashlib.sha256(content).hexdigest()
    job_id = env.conn.execute(
        "INSERT INTO acquisition_jobs (scope, ref, title, artist, isrc, status, "
        "library_track_id, phase, published_path, published_sha256, output_path) "
        "VALUES ('library', ?, 'Instant Crush', 'Daft Punk', ?, 'running', "
        "?, 'published', ?, ?, ?)",
        (str(ref), ISRC, library_track_id, str(published), digest, str(published)),
    ).lastrowid
    return job_id, published


def test_crash_before_track_ready_resumes_from_published_output(tmp_path):
    """Review P2: restart between publication and the owner update finishes
    from the existing file — no re-download, no ' - 2' duplicate."""

    def runner(*args, **kwargs):
        raise AssertionError("resume must not download again")

    env = make_env(tmp_path, runner=runner)
    _enable_acquisition(env, tmp_path)
    track = seed_library_missing(env.conn)
    job_id, published = _seed_published_job(
        env, ref=track["id"], library_track_id=track["id"]
    )

    worker = api.AcquisitionWorker(env.deps)
    worker.start()
    try:
        _wait_for(
            lambda: api._job_row(env.conn, job_id)["status"] == "downloaded"
        )
    finally:
        assert worker.stop()

    job = api._job_row(env.conn, job_id)
    assert job["output_path"] == str(published)
    resumed = repos.get_track(env.conn, track["id"])
    assert resumed["status"] == "ready"
    assert resumed["staging_file_path"] == str(published)
    assert sorted(path.name for path in published.parent.iterdir()) == ["crush.mp3"]


def test_crash_after_track_ready_never_fails_the_pair(tmp_path):
    """Review P2: restart after the owner already turned 'ready' completes the
    job instead of downgrading both to failed."""

    def runner(*args, **kwargs):
        raise AssertionError("resume must not download again")

    env = make_env(tmp_path, runner=runner)
    _enable_acquisition(env, tmp_path)
    track = seed_library_missing(env.conn)
    job_id, published = _seed_published_job(
        env, ref=track["id"], library_track_id=track["id"]
    )
    env.conn.execute(
        "UPDATE library_tracks SET status = 'ready', staging_file_path = ? "
        "WHERE id = ?",
        (str(published), track["id"]),
    )

    worker = api.AcquisitionWorker(env.deps)
    worker.start()
    try:
        _wait_for(
            lambda: api._job_row(env.conn, job_id)["status"] == "downloaded"
        )
    finally:
        assert worker.stop()

    resumed = repos.get_track(env.conn, track["id"])
    assert resumed["status"] == "ready"
    assert sorted(path.name for path in published.parent.iterdir()) == ["crush.mp3"]


def test_relink_retry_reuses_published_output_without_redownload(
    tmp_path, monkeypatch
):
    """Review P2: a relink_blocked retry resumes the persisted output."""

    def runner(*args, **kwargs):
        raise AssertionError("relink retry must not download again")

    env = make_env(
        tmp_path,
        rows=[
            {
                "content_id": "42",
                "title": "Instant Crush",
                "artist": "Daft Punk",
                "isrc": ISRC,
                "file_missing": True,
                "file_path": "/missing.mp3",
            }
        ],
        runner=runner,
    )
    _enable_acquisition(env, tmp_path)
    destination_dir = env.storage / "rekordbox" / "Collection"
    destination_dir.mkdir(parents=True, exist_ok=True)
    published = destination_dir / "crush.mp3"
    published.write_bytes(b"published audio")
    digest = hashlib.sha256(b"published audio").hexdigest()
    previous = env.conn.execute(
        "INSERT INTO acquisition_jobs (scope, ref, title, artist, isrc, status, "
        "relink, anlz_consent, phase, published_path, published_sha256, output_path, error) "
        "VALUES ('collection', '42', 'Instant Crush', 'Daft Punk', ?, "
        "'relink_blocked', 1, 1, 'published', ?, ?, ?, 'rekordbox_open')",
        (ISRC, str(published), digest, str(published)),
    ).lastrowid
    relinked = []
    monkeypatch.setattr(
        api.missing_service,
        "relink_collection_file",
        lambda *args, **kwargs: relinked.append(args) or "stored/crush.mp3",
    )

    job = env.client.post(
        "/api/acquisition/jobs",
        json={"scope": "collection", "content_id": "42", "relink": True,
              "anlz_consent": True},
    ).json()

    assert job["id"] == previous
    assert job["status"] == "relinked"
    assert job["stored_path"] == "stored/crush.mp3"
    assert len(relinked) == 1
    assert sorted(path.name for path in destination_dir.iterdir()) == ["crush.mp3"]


def test_ref_spellings_share_one_active_job(tmp_path):
    """Review P2: '01' and '1' resolve to the same owner and the same job."""
    env = make_env(tmp_path)
    _enable_acquisition(env, tmp_path)
    track_id = seed_event_missing(env.conn)

    first = env.client.post(
        "/api/acquisition/jobs",
        json={"scope": "event", "row_id": f"0{track_id}", "enqueue": True},
    )
    second = env.client.post(
        "/api/acquisition/jobs",
        json={"scope": "event", "row_id": str(track_id), "enqueue": True},
    )

    assert first.status_code == 202 and second.status_code == 202
    assert first.json()["id"] == second.json()["id"]
    assert first.json()["ref"] == str(track_id)
    active = env.conn.execute(
        "SELECT COUNT(*) FROM acquisition_jobs WHERE status IN ('queued', 'running')"
    ).fetchone()[0]
    assert active == 1


def test_event_staging_dir_pointing_at_another_event_is_refused(tmp_path):
    """Review P2: event A must never publish into event B's directory."""
    env = make_env(tmp_path)
    _enable_acquisition(env, tmp_path)
    event_a = events_service.create_event(env.conn, env.storage, "Event A", manual=True)
    event_b = events_service.create_event(env.conn, env.storage, "Event B", manual=True)
    env.conn.execute(
        "UPDATE events SET staging_dir = ? WHERE id = ?",
        (event_b["staging_dir"], event_a["id"]),
    )
    track = events_service.add_track(
        env.conn, event_a, title="Instant Crush", artist="Daft Punk"
    )
    env.conn.execute(
        "UPDATE event_tracks SET isrc = ?, status = 'missing' WHERE id = ?",
        (ISRC, track["id"]),
    )

    response = env.client.post(
        "/api/acquisition/jobs", json={"scope": "event", "row_id": track["id"]}
    )
    assert response.status_code == 400
    assert "does not match event" in response.json()["message"]

    # Legacy migration applies the same slug binding.
    with pytest.raises(ValueError, match="does not match event"):
        acquisition.event_audio_destination(
            env.storage, event_b["staging_dir"], event_slug=event_a["slug"]
        )


def test_migration_0008_canonicalizes_and_dedupes_a_v6_database(tmp_path):
    """Review P2: a v6 database with duplicate spellings, orphans and
    non-canonical refs migrates to one active job per canonical owner."""
    db = tmp_path / "v6.db"
    conn = appdb.connect(db)
    try:
        for version, _name, sql in appdb._scripts()[:6]:
            conn.execute("BEGIN")
            for stmt in appdb._statements(sql):
                conn.execute(stmt)
            conn.execute(f"PRAGMA user_version = {version}")
            conn.execute("COMMIT")
        conn.execute(
            "INSERT INTO events (name, slug, default_tag) VALUES ('E', 'e', 'E')"
        )
        conn.execute(
            "INSERT INTO event_tracks (event_id, title, status) "
            "VALUES (1, 'T', 'missing')"
        )
        # Duplicate active jobs through ref spellings, plus an orphan ref.
        conn.execute(
            "INSERT INTO acquisition_jobs (scope, ref, title, status) "
            "VALUES ('event', '1', 'canonical', 'queued')"
        )
        conn.execute(
            "INSERT INTO acquisition_jobs (scope, ref, title, status) "
            "VALUES ('event', '01', 'spelled', 'running')"
        )
        conn.execute(
            "INSERT INTO acquisition_jobs (scope, ref, title, status) "
            "VALUES ('event', '999', 'orphan', 'queued')"
        )

        assert appdb.migrate(conn) >= 8

        rows = conn.execute(
            "SELECT ref, status, event_track_id FROM acquisition_jobs ORDER BY id"
        ).fetchall()
        assert (rows[0]["ref"], rows[0]["status"], rows[0]["event_track_id"]) == (
            "1",
            "queued",
            1,
        )
        # The '01' spelling was canonicalized then superseded as a duplicate.
        assert (rows[1]["ref"], rows[1]["status"]) == ("1", "failed")
        # The orphan keeps its ref and no owner id.
        assert (rows[2]["ref"], rows[2]["event_track_id"]) == ("999", None)

        # The partial unique index guards the owner id itself.
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO acquisition_jobs (scope, ref, title, status, "
                "event_track_id) VALUES ('event', 'another', 'dup', 'queued', 1)"
            )
    finally:
        conn.close()


def test_a_component_that_hangs_is_stopped(tmp_path):
    """One worker: a download that never ends would hold all the others."""
    hang = [sys.executable, "-c", "import time; time.sleep(60)"]
    for options, code in (({"timeout": 0.3}, "operation_timeout"),
                          ({"timeout": 60, "cancelled": lambda: True}, "operation_cancelled")):
        started = time.monotonic()
        with pytest.raises(ValueError, match=code):
            acquisition.run_component(hang, **options)
        assert time.monotonic() - started < 10
    echo = [sys.executable, "-c", "import sys; print(sys.stdin.read()); sys.exit(3)"]
    done = acquisition.run_component(echo, timeout=30, input=b"x" * 200_000)
    assert (done.returncode, len(done.stdout.strip())) == (3, 200_000)


def test_a_web_download_is_named_after_its_track(tmp_path):
    name = acquisition.audio_filename
    assert name("Lumen", "Riviera", ".m4a") == "Lumen - Riviera.m4a"
    assert name("AC/DC", 'What? "Live": 1/2', ".mp3") == "AC_DC - What_ _Live_ 1_2.mp3"
    assert name(None, "..", ".mp3") is None and name("Lumen", None, ".mp3") is None
    assert len(name("é" * 300, "x", ".m4a").encode()) < 220
    (tmp_path / "Lumen - Riviera.m4a").touch()
    planned = acquisition.plan_publish_destination(tmp_path / "audio.m4a", tmp_path, "Lumen - Riviera.m4a")
    assert planned.name == "Lumen - Riviera - 2.m4a"
