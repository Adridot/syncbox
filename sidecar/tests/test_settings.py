"""Tests for the single settings store (SPEC-UNIFIED 5.10)."""

import pytest

from syncbox import appdb
from syncbox.settings import DEFAULTS, Settings, validate_directory


@pytest.fixture
def settings(tmp_path):
    conn = appdb.open_app_db(tmp_path / "app.db")
    return Settings(conn)


def test_defaults_apply_at_read_without_writing(settings):
    assert settings.get("backup_retention") == 20
    assert settings.get("language") == ""
    assert settings.get("deezer_acquisition_enabled") is False
    assert settings.all() == DEFAULTS
    # Reading must not have persisted anything (never re-saved at boot).
    stored = settings._conn.execute("SELECT COUNT(*) FROM settings").fetchone()[0]
    assert stored == 0


def test_update_round_trip(settings):
    out = settings.update({"backup_retention": 30, "language": "fr"})
    assert out["backup_retention"] == 30
    assert settings.get("language") == "fr"


def test_blank_credential_preserves_stored_value(settings):
    settings.update({"spotify_client_id": "abc123"})
    settings.update({"spotify_client_id": ""})
    assert settings.get("spotify_client_id") == "abc123"
    settings.update({"spotify_client_id": None})
    assert settings.get("spotify_client_id") == "abc123"


def test_blank_non_credential_is_stored(settings):
    settings.update({"storage_root": "/tmp/x"})
    settings.update({"storage_root": ""})
    assert settings.get("storage_root") == ""


def test_unknown_key_rejected(settings):
    with pytest.raises(KeyError):
        settings.update({"deezer_arl": "nope"})  # secrets never live in settings
    with pytest.raises(KeyError):
        settings.get("arl")


def test_wrong_type_rejected_and_rolled_back(settings):
    with pytest.raises(TypeError):
        settings.update({"language": "fr", "backup_retention": "many"})
    with pytest.raises(TypeError):
        settings.update({"language": "fr", "backup_retention": True})
    with pytest.raises(ValueError):
        settings.update({"language": "fr", "backup_retention": -1})
    # the whole update rolled back - language untouched
    assert settings.get("language") == ""


def test_validate_directory(tmp_path, monkeypatch):
    assert validate_directory("") == (False, "empty")
    assert validate_directory("relative/path") == (False, "not absolute")
    assert validate_directory(str(tmp_path / "missing")) == (False, "not found")
    assert validate_directory(str(tmp_path)) == (True, "ok")
    # the empty folder macOS can leave in /Volumes is not the drive
    monkeypatch.setattr("syncbox.settings.unmounted_volume", lambda path: "TOUR")
    assert validate_directory(str(tmp_path)) == (False, "not found")
