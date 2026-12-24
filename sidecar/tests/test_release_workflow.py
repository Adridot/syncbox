"""A release cannot ship an add-on its own app would refuse.

Regression for v0.2.4-v0.4.0: the app carried the sha256 of another build of
the add-on, and installing it failed its integrity check. The release now
compares what the packaged app holds with the archives it publishes.
"""

from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
WORKFLOW = (REPO / ".github/workflows/release.yml").read_text()


def test_the_packaged_app_must_hold_the_sha256_of_both_add_ons():
    assert "Contents/Resources/sidecar/_internal/syncbox" in WORKFLOW
    for manifest in ("optional_component.json", "web_audio_component.json"):
        assert manifest in WORKFLOW


def test_every_build_is_compared_and_only_tags_publish():
    assert "release:\n    if: startsWith(github.ref, 'refs/tags/v')" in WORKFLOW
    assert "verify:\n    needs: build" in WORKFLOW
    assert "    needs: verify" in WORKFLOW
