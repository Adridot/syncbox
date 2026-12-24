"""Set the version everywhere it is written: python3 scripts/set_version.py X.Y.Z

sidecar/tests/test_version_single_source.py checks the result.
"""

import json
import re
import subprocess
import sys
from datetime import datetime, time, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
VERSION = r"\d+\.\d+\.\d+"
PLACES = {
    "ui/package.json": rf'("version": "){VERSION}',
    "shell/package.json": rf'("version": "){VERSION}',
    "shell/src-tauri/Cargo.toml": rf'(?m)^(version = "){VERSION}',
    "shell/src-tauri/Cargo.lock": rf'(name = "syncbox-shell"\nversion = "){VERSION}',
    "sidecar/pyproject.toml": rf'(?m)^(version = "){VERSION}',
    "sidecar/uv.lock": rf'(name = "syncbox"\nversion = "){VERSION}',
    "sidecar/src/syncbox/web_audio.py": rf'(?m)^(VERSION = "){VERSION}',
    "optional-component/pyproject.toml": rf'(?m)^(version = "){VERSION}',
    "optional-component/uv.lock": rf'(name = "syncbox-deezer-component"\nversion = "){VERSION}',
    "web-audio-component/pyproject.toml": rf'(?m)^(version = "){VERSION}',
    "web-audio-component/uv.lock": rf'(name = "syncbox-web-audio-component"\nversion = "){VERSION}',
    "README.md": rf"(Syncbox-|/releases/tag/v){VERSION}",
}


def main() -> None:
    if len(sys.argv) != 2 or not re.fullmatch(VERSION, sys.argv[1]):
        raise SystemExit(__doc__)
    version = sys.argv[1]
    for name, pattern in PLACES.items():
        path = REPO / name
        text, found = re.subn(pattern, rf"\g<1>{version}", path.read_text())
        if not found:
            raise SystemExit(f"no version found in {name}")
        path.write_text(text)
    # The date of every file in the archives, so that two builds are identical.
    day = datetime.combine(datetime.now(timezone.utc), time(), timezone.utc)
    path = REPO / "release-build.json"
    build = json.loads(path.read_text())
    build["release"] |= {
        "version": version,
        "source_date_epoch_utc": day.strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    build["source_date_epoch"] = int(day.timestamp())
    path.write_text(json.dumps(build, indent=2, sort_keys=True) + "\n")
    subprocess.run(
        [REPO / "sidecar/.venv/bin/python", "scripts/generate_release_licenses.py"],
        cwd=REPO, check=True,
    )


if __name__ == "__main__":
    main()
