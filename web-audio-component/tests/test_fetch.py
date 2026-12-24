import io
from pathlib import Path
import sys
import urllib.error

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import build_web_audio_native as native  # noqa: E402


def _site(monkeypatch, *answers):
    left = list(answers)

    def urlopen(request, timeout):
        answer = left.pop(0)
        if isinstance(answer, bytes):
            return io.BytesIO(answer)
        raise urllib.error.HTTPError(request.full_url, answer, "", {}, None)

    monkeypatch.setattr(native.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(native.time, "sleep", lambda _: None)
    return left


def test_a_site_down_for_a_moment_is_asked_again(monkeypatch):
    _site(monkeypatch, 503, 429, b"text")
    assert native.fetch("https://example.test/notice") == b"text"


def test_a_missing_file_fails_at_once_and_a_lasting_failure_in_the_end(monkeypatch):
    left = _site(monkeypatch, 404, b"never read")
    with pytest.raises(urllib.error.HTTPError):
        native.fetch("https://example.test/notice")
    assert left == [b"never read"]
    _site(monkeypatch, 503, 503, 503, 503)
    with pytest.raises(urllib.error.HTTPError):
        native.fetch("https://example.test/notice")
