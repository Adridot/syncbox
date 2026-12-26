"""A release cannot ship an add-on its own app would refuse.

Regression for v0.2.4-v0.4.0: the app carried the sha256 of another build of
the add-on, and installing it failed its integrity check. The release now
compares what the packaged app holds with the archives it publishes.
"""

from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
BUILD, RELEASE, CI = (
    (REPO / f".github/workflows/{name}.yml").read_text() for name in ("build", "release", "ci")
)


def test_the_packaged_app_must_hold_the_sha256_of_both_add_ons():
    assert "Contents/Resources/sidecar/_internal/syncbox" in BUILD
    for manifest in ("optional_component.json", "web_audio_component.json"):
        assert manifest in BUILD


def test_local_and_ci_builds_prepare_web_audio_before_freezing_the_app():
    bundle = (REPO / "scripts/build_macos_release.py").read_text()
    native = bundle.index("scripts/build_web_audio_native.py")
    tests = bundle.index("web-audio-component/tests", native)
    package = bundle.index("scripts/package_web_audio_component.py", tests)
    assert native < tests < package < bundle.index('"tauri",', package)
    assert "pnpm bundle:macos" in BUILD
    assert "if not web_manifest.is_file()" in (REPO / "sidecar/sidecar.spec").read_text()


def test_every_build_is_compared_and_only_tags_publish():
    assert "verify:\n    needs: build" in BUILD
    assert "gh release" not in BUILD + CI
    assert "release:\n    if: startsWith(github.ref, 'refs/tags/v')\n    needs: build" in RELEASE


def test_a_pull_request_that_breaks_the_package_cannot_be_merged():
    assert "uses: ./.github/workflows/build.yml" in CI
    assert "needs: [ui, engine, shell, touched, package]" in CI
