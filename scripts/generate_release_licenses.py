#!/usr/bin/env python3
"""Generate deterministic release license inventories and notice bundles."""

from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import os
import re
import shutil
import subprocess
import tempfile
import tomllib
from pathlib import Path

from packaging.licenses import InvalidLicenseExpression, canonicalize_license_expression
from packaging.markers import Marker, default_environment

REPO = Path(__file__).resolve().parents[1]
OUTPUT = REPO / "release" / "licenses"
PYTHON_RUNTIME_LICENSES = (
    REPO / "release/license-overrides/python-build-standalone"
)
LICENSE_NAMES = re.compile(
    r"^(?:licen[cs]e|copying|notice|copyright|authors|unlicense)", re.IGNORECASE
)
CANONICAL = re.compile(r"[-_.]+")
LICENSE_OVERRIDES = {
    "aiofiles": "Apache-2.0",
    "aiosignal": "Apache-2.0",
    "deezer-py": "GPL-3.0-or-later",
    "markdown-it-py": "MIT",
    "mdurl": "MIT",
    "multidict": "Apache-2.0",
    "pathvalidate": "MIT",
    "pyinstaller": "GPL-2.0-or-later WITH Bootloader-exception",
    "pycryptodomex": "BSD-2-Clause AND LicenseRef-Public-Domain",
    "pyinstaller-hooks-contrib": "GPL-2.0-or-later AND Apache-2.0",
    "pyrekordbox": "MIT",
    "python-dateutil": "Apache-2.0 OR BSD-3-Clause",
    "sqlcipher3-wheels": "Zlib",
    "streamrip": "GPL-3.0-only",
}
RUST_LICENSE_OVERRIDE_DIR = REPO / "release/license-overrides/rust"
RUST_LICENSE_OVERRIDE_GROUPS = {
    "alloc-stdlib": ("alloc-stdlib-LICENSE",),
    "block2": ("objc2-LICENSE.md", "SPDX-3.28.0-MIT.txt"),
    "dispatch2": (
        "objc2-LICENSE.md",
        "SPDX-3.28.0-Apache-2.0.txt",
        "SPDX-3.28.0-MIT.txt",
        "SPDX-3.28.0-Zlib.txt",
    ),
    "objc2": ("objc2-LICENSE.md", "SPDX-3.28.0-MIT.txt"),
    "objc2-encode": ("objc2-LICENSE.md", "SPDX-3.28.0-MIT.txt"),
    "objc2-foundation": ("objc2-LICENSE.md", "SPDX-3.28.0-MIT.txt"),
    "selectors": ("SPDX-3.28.0-MPL-2.0.txt",),
    "unic-char-property": ("rust-unic-COPYRIGHT.md", "rust-unic-LICENSE-APACHE", "rust-unic-LICENSE-MIT"),
    "unic-char-range": ("rust-unic-COPYRIGHT.md", "rust-unic-LICENSE-APACHE", "rust-unic-LICENSE-MIT"),
    "unic-common": ("rust-unic-COPYRIGHT.md", "rust-unic-LICENSE-APACHE", "rust-unic-LICENSE-MIT"),
    "unic-ucd-ident": ("rust-unic-COPYRIGHT.md", "rust-unic-LICENSE-APACHE", "rust-unic-LICENSE-MIT"),
    "unic-ucd-version": ("rust-unic-COPYRIGHT.md", "rust-unic-LICENSE-APACHE", "rust-unic-LICENSE-MIT"),
}
for _framework in (
    "app-kit",
    "cloud-kit",
    "core-data",
    "core-foundation",
    "core-graphics",
    "core-image",
    "core-text",
    "core-video",
    "exception-helper",
    "quartz-core",
    "uniform-type-identifiers",
    "web-kit",
):
    RUST_LICENSE_OVERRIDE_GROUPS[f"objc2-{_framework}"] = (
        "objc2-LICENSE.md",
        "SPDX-3.28.0-Apache-2.0.txt",
        "SPDX-3.28.0-MIT.txt",
        "SPDX-3.28.0-Zlib.txt",
    )
ACCEPTED_REVIEW_LICENSES = {
    "base": {
        ("bidict", "MPL-2.0"),
        ("certifi", "MPL-2.0"),
        ("cssparser", "MPL-2.0"),
        ("cssparser-macros", "MPL-2.0"),
        ("dtoa-short", "MPL-2.0"),
        ("mutagen", "GPL-2.0-or-later"),
        ("option-ext", "MPL-2.0"),
        ("pyinstaller-bootloader", "GPL-2.0-or-later WITH Bootloader-exception"),
        ("selectors", "MPL-2.0"),
    },
    "optional": {
        ("certifi", "MPL-2.0"),
        ("deezer-py", "GPL-3.0-or-later"),
        ("mutagen", "GPL-2.0-or-later"),
        ("pyinstaller-bootloader", "GPL-2.0-or-later WITH Bootloader-exception"),
        ("streamrip", "GPL-3.0-only"),
    },
}
PERMISSIVE_LICENSES = {
    "0BSD",
    "Apache-2.0",
    "BSD-2-Clause",
    "BSD-3-Clause",
    "CC0-1.0",
    "HPND",
    "IJG",
    "ISC",
    "MIT",
    "MIT-0",
    "OFL-1.1",
    "PSF-2.0",
    "Unicode-3.0",
    "Unlicense",
    "Zlib",
    "bzip2-1.0.6",
    "libtiff",
    "MIT-open-group",
    "X11",
}
CUSTOM_LICENSE_EXCEPTIONS = {
    "base": {
        ("cpython", "LicenseRef-CPython-Composite"),
        (
            "python-build-standalone-cpython",
            "LicenseRef-CPython-and-Statically-Linked-Components",
        ),
        ("sqlite", "LicenseRef-SQLite-Public-Domain"),
    },
    "optional": {
        ("cpython", "LicenseRef-CPython-Composite"),
        (
            "libtiff",
            "libtiff AND LicenseRef-libtiff-LZW",
        ),
        ("xz liblzma", "LicenseRef-XZ-Utils-Public-Domain"),
        ("pycryptodomex", "BSD-2-Clause AND LicenseRef-Public-Domain"),
        (
            "python-build-standalone-cpython",
            "LicenseRef-CPython-and-Statically-Linked-Components",
        ),
        ("sqlite", "LicenseRef-SQLite-Public-Domain"),
    },
}
CARGO_LICENSE_ALIASES = {
    ("brotli-decompressor", "BSD-3-Clause/MIT"): "BSD-3-Clause OR MIT",
    ("fnv", "Apache-2.0 / MIT"): "Apache-2.0 OR MIT",
    ("same-file", "Unlicense/MIT"): "Unlicense OR MIT",
    ("walkdir", "Unlicense/MIT"): "Unlicense OR MIT",
}
PROJECT_ASSET_SPECS = (
    (
        "shell/src-tauri/icons/icon.icns",
        "Contents/Resources/icon.icns",
        "bundle-file",
    ),
    (
        "shell/src-tauri/icons/128x128@2x.png",
        "Contents/MacOS/syncbox-shell",
        "embedded-exact-bytes",
    ),
    (
        "ui/src/assets/logo.png",
        "Contents/MacOS/syncbox-shell",
        "embedded-exact-bytes",
    ),
)


def canonical(name: str) -> str:
    return CANONICAL.sub("-", name).lower()


def normalized_license(name: str, expression: str, ecosystem: str) -> str:
    if ecosystem == "rust":
        expression = CARGO_LICENSE_ALIASES.get(
            (canonical(name), expression), expression
        )
    try:
        return str(canonicalize_license_expression(expression))
    except InvalidLicenseExpression as error:
        raise SystemExit(
            f"invalid SPDX license expression for {ecosystem} package {name}: "
            f"{expression!r}"
        ) from error


def license_ids(expression: str) -> set[str]:
    return {
        token
        for token in expression.replace("(", " ( ").replace(")", " ) ").split()
        if token not in {"AND", "OR", "WITH", "(", ")"}
    }


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def command(*args: str, cwd: Path = REPO) -> str:
    result = subprocess.run(args, cwd=cwd, capture_output=True, text=True)
    if result.returncode:
        raise SystemExit(result.stderr.strip() or result.stdout.strip())
    return result.stdout


def source_tree_sha256(root: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted(root.rglob("*"), key=lambda item: item.relative_to(root).as_posix()):
        if path.is_symlink():
            raise SystemExit(f"local dependency contains a symlink: {path}")
        if not path.is_file():
            continue
        relative = path.relative_to(root).as_posix().encode()
        data = path.read_bytes()
        digest.update(len(relative).to_bytes(4, "big"))
        digest.update(relative)
        digest.update((path.stat().st_mode & 0o777).to_bytes(2, "big"))
        digest.update(len(data).to_bytes(8, "big"))
        digest.update(data)
    return digest.hexdigest()


def source_from_lock(package: dict, lock_path: Path) -> dict:
    if package.get("source", {}).get("git"):
        return {"source": package["source"]["git"]}
    if package.get("source", {}).get("directory"):
        raw = Path(package["source"]["directory"])
        lexical = lock_path.parent / raw
        if lexical.is_symlink():
            raise SystemExit(f"local dependency is a symlink: {lexical}")
        root = lexical.resolve()
        try:
            relative = root.relative_to(REPO.resolve())
        except ValueError as error:
            raise SystemExit(f"local dependency escapes the repository: {raw}") from error
        if not root.is_dir():
            raise SystemExit(f"local dependency is not a directory: {raw}")
        version = json.loads((REPO / "ui/package.json").read_text())["version"]
        result = {
            "source": (
                f"https://github.com/Adridot/syncbox/tree/v{version}/"
                f"{relative.as_posix()}"
            ),
            "source_path": relative.as_posix(),
            "source_tree_sha256": source_tree_sha256(root),
        }
        if canonical(package["name"]) == "sqlcipher3-wheels":
            result.update(
                {
                    "upstream_source": (
                        "https://files.pythonhosted.org/packages/40/cf/"
                        "5ea192a45c79e93a1a05fed799e502ceb1bd728479d3dfeb7bd5cc7a661c/"
                        "sqlcipher3-0.7.0.tar.gz"
                    ),
                    "upstream_source_sha256": (
                        "715dca2516237cd0511b0ba1e14ec2091cb32bf7f0b5988b04115b4f908d4b66"
                    ),
                    "upstream_source_size": 2796505,
                    "upstream_version": "0.7.0",
                }
            )
        return result
    if package.get("sdist", {}).get("url"):
        return {
            "source": package["sdist"]["url"],
            "source_sha256": package["sdist"]["hash"].removeprefix("sha256:"),
            "source_size": package["sdist"]["size"],
        }
    wheels = package.get("wheels", [])
    if wheels:
        return {
            "source": wheels[0]["url"],
            "source_sha256": wheels[0]["hash"].removeprefix("sha256:"),
            "source_size": wheels[0]["size"],
        }
    return {"source": "project source tree"}


def runtime_python_packages(lock_path: Path, root_name: str, python: str) -> dict:
    lock = tomllib.loads(lock_path.read_text())
    packages = {canonical(item["name"]): item for item in lock["package"]}
    environment = default_environment()
    environment.update(
        {
            "platform_machine": "arm64",
            "python_full_version": python,
            "python_version": ".".join(python.split(".")[:2]),
            "sys_platform": "darwin",
        }
    )
    pending = [canonical(item["name"]) for item in packages[root_name]["dependencies"]]
    result = {}
    while pending:
        name = pending.pop()
        if name in result:
            continue
        package = packages[name]
        result[name] = package
        for dependency in package.get("dependencies", []):
            marker = dependency.get("marker")
            if marker and not Marker(marker).evaluate(environment=environment):
                continue
            pending.append(canonical(dependency["name"]))
    return result


def distributions(site_packages: Path) -> dict[str, importlib.metadata.Distribution]:
    return {
        canonical(dist.metadata["Name"]): dist
        for dist in importlib.metadata.distributions(path=[str(site_packages)])
        if dist.metadata.get("Name")
    }


def installed_license(dist: importlib.metadata.Distribution, name: str) -> str:
    raw_declared = (
        dist.metadata.get("License-Expression")
        or dist.metadata.get("License")
        or ""
    )
    declared = raw_declared.splitlines()[0].strip() if raw_declared.splitlines() else ""
    if name in LICENSE_OVERRIDES:
        return LICENSE_OVERRIDES[name]
    if declared == "MPL 2.0":
        return "MPL-2.0"
    if not declared:
        raise SystemExit(f"missing license metadata for Python package {name}")
    return declared


def copy_file(source: Path, destination: Path) -> dict[str, str]:
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, destination)
    legal_root = next(
        parent for parent in destination.parents if parent.name in {"base", "optional"}
    )
    return {
        "path": destination.relative_to(legal_root).as_posix(),
        "sha256": sha256(destination),
    }


def copy_distribution_licenses(
    dist: importlib.metadata.Distribution,
    output: Path,
    ecosystem: str,
    name: str,
    version: str,
) -> list[dict[str, str]]:
    candidates = []
    for item in dist.files or ():
        relative = Path(str(item))
        if "licenses" not in {part.lower() for part in relative.parts} and not LICENSE_NAMES.match(
            relative.name
        ):
            continue
        source = Path(dist.locate_file(item))
        if source.is_file() and not source.is_symlink():
            candidates.append((relative.as_posix(), source))
    if not candidates:
        raise SystemExit(f"missing installed license file for {ecosystem} package {name}")
    copied = []
    for index, (_, source) in enumerate(sorted(candidates)):
        destination = (
            output
            / "texts"
            / ecosystem
            / f"{name}-{version}"
            / f"{index:02d}-{source.name}"
        )
        copied.append(copy_file(source, destination))
    return copied


def python_inventory(
    target: str,
    output: Path,
    lock_path: Path,
    root_name: str,
    python: str,
    site_packages: Path,
) -> list[dict]:
    locked = runtime_python_packages(lock_path, root_name, python)
    all_locked = {
        canonical(item["name"]): item
        for item in tomllib.loads(lock_path.read_text())["package"]
    }
    installed = distributions(site_packages)
    entries = []
    for name, package in sorted(locked.items()):
        dist = installed.get(name)
        if dist is None or dist.version != package["version"]:
            raise SystemExit(f"Python environment drift for {name} {package['version']}")
        entries.append(
            {
                "ecosystem": "python",
                "license": installed_license(dist, name),
                "license_files": copy_distribution_licenses(
                    dist, output, "python", name, dist.version
                ),
                "name": name,
                "scope": f"{target}-runtime",
                "version": dist.version,
                **source_from_lock(package, lock_path),
            }
        )
    for name, dist in sorted(installed.items()):
        if name in locked or name == root_name or name not in all_locked:
            continue
        package = all_locked[name]
        if package.get("version") != dist.version:
            raise SystemExit(f"Python build environment drift for {name}")
        entries.append(
            {
                "distributed": False,
                "ecosystem": "python-build",
                "license": installed_license(dist, name),
                "license_files": copy_distribution_licenses(
                    dist, output, "python-build", name, dist.version
                ),
                "name": name,
                "scope": f"{target}-build-only",
                "version": dist.version,
                **source_from_lock(package, lock_path),
            }
        )
    return entries


def pnpm_integrities() -> dict[tuple[str, str], str]:
    result = {}
    current = None
    in_packages = False
    for line in (REPO / "pnpm-lock.yaml").read_text().splitlines():
        if line == "packages:":
            in_packages = True
            continue
        if in_packages and line == "snapshots:":
            break
        if not in_packages:
            continue
        package_match = re.match(r"^  (['\"]?)(.+)\1:$", line)
        if package_match:
            key = package_match.group(2)
            if "@" not in key:
                current = None
                continue
            name, raw_version = key.rsplit("@", 1)
            current = (name, raw_version.split("(", 1)[0])
            continue
        integrity_match = re.search(r"integrity: ([^},]+)", line)
        if current and integrity_match:
            result[current] = integrity_match.group(1).strip()
    return result


def bundled_npm_packages() -> list[tuple[str, str]]:
    """What Vite puts in the interface, not what its dependencies install."""
    with tempfile.TemporaryDirectory(prefix="syncbox-ui-") as raw:
        subprocess.run(
            [
                "node",
                "--input-type=module",
                "--eval",
                "import { build } from 'vite'; await build({ logLevel: 'error', build: "
                "{ outDir: process.env.SYNCBOX_UI_OUT, emptyOutDir: true, "
                "license: { fileName: 'licenses.json' } } })",
            ],
            cwd=REPO / "ui",
            env={**os.environ, "SYNCBOX_UI_OUT": raw},
            check=True,
        )
        packages = json.loads((Path(raw) / "licenses.json").read_text())
    return sorted((item["name"], item["version"]) for item in packages)


def node_inventory(output: Path) -> list[dict]:
    integrities = pnpm_integrities()
    entries = []
    for name, version in bundled_npm_packages():
        package_root = next(
            (REPO / "node_modules/.pnpm").glob(
                f"{name.replace('/', '+')}@{version}*/node_modules/{name}"
            )
        )
        metadata = json.loads((package_root / "package.json").read_text())
        license_name = metadata.get("license")
        if not isinstance(license_name, str) or not license_name:
            raise SystemExit(f"missing npm license metadata for {name}")
        files = [
            path
            for path in sorted(package_root.iterdir())
            if path.is_file() and not path.is_symlink() and LICENSE_NAMES.match(path.name)
        ]
        if not files:
            raise SystemExit(f"missing npm license file for {name}@{version}")
        copied = [
            copy_file(
                path,
                output
                / "texts"
                / "javascript"
                / f"{canonical(name)}-{version}"
                / f"{index:02d}-{path.name}",
            )
            for index, path in enumerate(files)
        ]
        entries.append(
            {
                "ecosystem": "javascript",
                "license": license_name,
                "license_files": copied,
                "name": name,
                "source_integrity": integrities[(name, version)],
                "scope": "base-production",
                "source": f"https://registry.npmjs.org/{name}/-/{name.rsplit('/', 1)[-1]}-{version}.tgz",
                "version": version,
            }
        )
    return entries


def rust_inventory(output: Path) -> list[dict]:
    metadata = json.loads(
        command(
            "cargo",
            "metadata",
            "--locked",
            "--filter-platform",
            "aarch64-apple-darwin",
            "--format-version",
            "1",
            cwd=REPO / "shell/src-tauri",
        )
    )
    packages = {
        (item["name"], item["version"]): item for item in metadata["packages"]
    }
    runtime = {
        match.groups()
        for line in command(
            "cargo",
            "tree",
            "--locked",
            "--target",
            "aarch64-apple-darwin",
            "--edges",
            "normal",
            "--prefix",
            "none",
            "--format",
            "{p}",
            cwd=REPO / "shell/src-tauri",
        ).splitlines()
        if (match := re.match(r"^(\S+) v(\S+)", line))
    }
    cargo_lock = {
        (item["name"], item["version"]): item
        for item in tomllib.loads((REPO / "shell/src-tauri/Cargo.lock").read_text())[
            "package"
        ]
    }
    entries = []
    for identifier in sorted(runtime):
        package = packages[identifier]
        if package["name"] == "syncbox-shell":
            continue
        license_name = package.get("license")
        if not license_name:
            raise SystemExit(f"missing Cargo license metadata for {package['name']}")
        package_root = Path(package["manifest_path"]).parent
        files = [
            path
            for path in sorted(package_root.iterdir())
            if path.is_file() and not path.is_symlink() and LICENSE_NAMES.match(path.name)
        ]
        if package.get("license_file"):
            files.append((package_root / package["license_file"]).resolve(strict=True))
        files = sorted(set(files))
        override_names = ()
        if not files and package["name"] in RUST_LICENSE_OVERRIDE_GROUPS:
            override_names = RUST_LICENSE_OVERRIDE_GROUPS[package["name"]]
            files = [RUST_LICENSE_OVERRIDE_DIR / name for name in override_names]
        if not files:
            raise SystemExit(
                f"missing Cargo license file for {package['name']} {package['version']}"
            )
        copied = [
            copy_file(
                path,
                output
                / "texts"
                / "rust"
                / f"{package['name']}-{package['version']}"
                / f"{index:02d}-{path.name}",
            )
            for index, path in enumerate(files)
        ]
        if license_name == "MIT/Apache-2.0":
            license_name = "MIT OR Apache-2.0"
        lock_package = cargo_lock[identifier]
        entry = {
            "crate_checksum": lock_package.get("checksum"),
            "ecosystem": "rust",
            "license": license_name,
            "license_files": copied,
            "name": package["name"],
            "repository": package.get("repository"),
            "scope": "base-runtime",
            "source": f"https://crates.io/crates/{package['name']}/{package['version']}",
            "version": package["version"],
        }
        vcs_path = package_root / ".cargo_vcs_info.json"
        vcs_commit = None
        if vcs_path.is_file():
            vcs_commit = json.loads(vcs_path.read_text()).get("git", {}).get("sha1")
            if vcs_commit:
                entry["source_commit"] = vcs_commit
        if override_names:
            override_sources = []
            for name in override_names:
                if name == "alloc-stdlib-LICENSE":
                    source = (
                        "https://raw.githubusercontent.com/dropbox/"
                        "rust-alloc-no-stdlib/"
                        "ae42d22078b98549e987d2f03d12df7b984fde47/LICENSE"
                    )
                elif name == "objc2-LICENSE.md":
                    if not vcs_commit:
                        raise SystemExit("missing objc2 source commit")
                    source = (
                        "https://raw.githubusercontent.com/madsmtm/objc2/"
                        f"{vcs_commit}/LICENSE.md"
                    )
                elif name.startswith("rust-unic-"):
                    if not vcs_commit:
                        raise SystemExit("missing rust-unic source commit")
                    upstream_name = name.removeprefix("rust-unic-")
                    source = (
                        "https://raw.githubusercontent.com/open-i18n/rust-unic/"
                        f"{vcs_commit}/{upstream_name}"
                    )
                elif name.startswith("SPDX-3.28.0-"):
                    source = (
                        "https://raw.githubusercontent.com/spdx/license-list-data/"
                        f"v3.28.0/text/{name.removeprefix('SPDX-3.28.0-')}"
                    )
                else:
                    raise SystemExit(f"missing Rust override provenance for {name}")
                override_sources.append(source)
            entry["license_file_sources"] = override_sources
        entries.append(entry)
    return entries


def build_runtime_entries(target: str, output: Path, site_packages: Path) -> list[dict]:
    if not PYTHON_RUNTIME_LICENSES.is_dir():
        raise SystemExit(f"missing pinned Python runtime license source: {PYTHON_RUNTIME_LICENSES}")
    pyinstaller = distributions(site_packages)["pyinstaller"]
    lock_path = REPO / (
        "sidecar/uv.lock" if target == "base" else "optional-component/uv.lock"
    )
    pyinstaller_lock = next(
        item
        for item in tomllib.loads(lock_path.read_text())["package"]
        if item["name"] == "pyinstaller"
    )
    bootloader_files = copy_distribution_licenses(
        pyinstaller,
        output,
        "build-runtime",
        "pyinstaller-bootloader",
        pyinstaller.version,
    )
    metadata = json.loads((REPO / "release-build.json").read_text())
    python_version = metadata[f"{target}_python"]["python"]
    provenance = metadata["python_build_standalone"]
    archive_key = "base_archive" if target == "base" else "optional_archive"
    components = [
        {
            "license": "LicenseRef-CPython-Composite",
            "license_file": "LICENSE.cpython.txt",
            "name": "CPython",
            "source": f"https://www.python.org/ftp/python/{python_version}/Python-{python_version}.tar.xz",
            "source_sha256": (
                "de414a57119abef52784d8993e341d53aed635fc2b05c2607d9f98a2c5b72032"
                if target == "base"
                else "abb0102e6d4ae027509bcb82327d9dd85515b44a3ba8ad538cfc5e9847029f68"
            ),
            "version": python_version,
        },
        {
            "license": "bzip2-1.0.6",
            "license_file": "LICENSE.bzip2.txt",
            "name": "bzip2",
            "source": "https://astral-sh.github.io/mirror/files/bzip2-1.0.8.tar.gz",
            "source_sha256": "ab5a03176ee106d3f0fa90e381da478ddae405918153cca248e682cd0c4a2269",
            "version": "1.0.8",
        },
        {
            "license": "MIT",
            "license_file": "LICENSE.expat.txt",
            "name": "Expat",
            "source": "https://github.com/libexpat/libexpat/releases/download/R_2_11_0/expat-2.11.0.tar.xz",
            "source_sha256": "61e7614b602201c28a189dafee78f5bceaee192bbde46a930752ff09cf5542fa",
            "version": "2.11.0",
        },
        {
            "license": "MIT",
            "license_file": "LICENSE.libffi.txt",
            "name": "libffi",
            "source": "https://github.com/libffi/libffi/releases/download/v3.8.2/libffi-3.8.2.tar.gz",
            "source_sha256": "a699fda2b090c4b46cb79cf60c4dacfce480eb05742c0de66acf3af174a47f92",
            "version": "3.8.2",
        },
        {
            "license": "ISC",
            "license_file": "LICENSE.liblzma.txt",
            "name": "XZ liblzma",
            "source": "https://github.com/tukaani-project/xz/releases/download/v5.8.4/xz-5.8.4.tar.gz",
            "source_sha256": "0014c7886930454fe8bd4228665b51af55eeae560ea135c9c4cd33f55b2591d9",
            "version": "5.8.4",
        },
        {
            "license": "BSD-3-Clause",
            "license_file": "LICENSE.libuuid.txt",
            "name": "libuuid",
            "source": "https://sourceforge.net/projects/libuuid/files/libuuid-1.0.3.tar.gz",
            "source_sha256": "46af3275291091009ad7f1b899de3d0cea0252737550e7919d17237997db5644",
            "version": "1.0.3",
        },
        {
            "license": "BSD-2-Clause",
            "license_file": "LICENSE.mpdecimal.txt",
            "name": "mpdecimal",
            "source": "https://www.bytereef.org/software/mpdecimal/releases/mpdecimal-4.0.0.tar.gz",
            "source_sha256": "942445c3245b22730fd41a67a7c5c231d11cb1b9936b9c0f76334fb7d0b4468c",
            "version": "4.0.0",
        },
        {
            "license": "Apache-2.0",
            "license_file": "LICENSE.openssl-3.txt",
            "name": "OpenSSL",
            "source": "https://github.com/openssl/openssl/releases/download/openssl-3.5.10/openssl-3.5.10.tar.gz",
            "source_sha256": "809c73022dfbda5dc7c6c6908cb838d59cbbace61c02f4e6b5cbf0b3c456ca03",
            "version": "3.5.10",
        },
        {
            "license": "LicenseRef-SQLite-Public-Domain",
            "license_file": "LICENSE.sqlite.txt",
            "name": "SQLite",
            "source": "https://www.sqlite.org/2026/sqlite-autoconf-3540100.tar.gz",
            "source_sha256": "926ef8d3eab93fbf6e06011901273eec076b25594a4e1cdadd50c987f4f6d64e",
            "version": "3.54.1",
        },
    ]
    if target == "base":
        components.append(
            {
                "license": "BSD-3-Clause",
                "license_file": "LICENSE.zstd.txt",
                "name": "Zstandard",
                "source": "https://github.com/meta/zstd/releases/download/v1.6.0/zstd-1.6.0.tar.gz",
                "source_sha256": "2ba599ae2a257976278e7e71e998433a387bfd18aa7b78678229fd5d84f5e9b8",
                "version": "1.6.0",
            }
        )
    runtime_files = []
    for component in components:
        source = PYTHON_RUNTIME_LICENSES / component.pop("license_file")
        copied = copy_file(source, output / "texts/python-runtime" / source.name)
        component["license_files"] = [copied]
        runtime_files.append(copied)
    entries = [
        {
            "archive": provenance[archive_key],
            "archive_sha256": provenance[f"{archive_key}_sha256"],
            "embedded": f"libpython{'.'.join(python_version.split('.')[:2])}.dylib and PyInstaller-selected built-in modules",
            "ecosystem": "native-runtime",
            "license": "LicenseRef-CPython-and-Statically-Linked-Components",
            "license_files": runtime_files,
            "name": "python-build-standalone-cpython",
            "scope": f"{target}-embedded-runtime",
            "source": (
                "https://github.com/astral-sh/python-build-standalone/"
                f"releases/tag/{provenance['release']}"
            ),
            "source_archive_sha256": provenance["source_archive_sha256"],
            "statically_linked_components": components,
            "system_dynamic_libraries_not_distributed": [
                "libedit.3.dylib",
                "libncurses.5.4.dylib",
                "libpanel.5.4.dylib",
                "libz.1.dylib 1.2.12",
            ],
            "version": f"{python_version}+{provenance['release']}",
        },
        {
            "ecosystem": "native-runtime",
            "license": "GPL-2.0-or-later WITH Bootloader-exception",
            "license_files": bootloader_files,
            "name": "pyinstaller-bootloader",
            "scope": f"{target}-executable-loader",
            "source": f"https://github.com/pyinstaller/pyinstaller/tree/v{pyinstaller.version}",
            "version": pyinstaller.version,
            "package_source": source_from_lock(pyinstaller_lock, lock_path),
        },
    ]
    return entries


def entry_license_files(entries: list[dict], ecosystem: str, name: str) -> list[dict]:
    return next(
        entry["license_files"]
        for entry in entries
        if entry["ecosystem"] == ecosystem and canonical(entry["name"]) == canonical(name)
    )


def native_override_files(output: Path, name: str, filenames: tuple[str, ...]) -> list[dict]:
    return [
        copy_file(
            REPO / "release/license-overrides/native" / filename,
            output / "texts/bundled-native" / name / filename,
        )
        for filename in filenames
    ]


def native_entries(target: str, output: Path, entries: list[dict]) -> list[dict]:
    if target == "base":
        return [
            {
                "bundled_components": [
                    {
                        "license": "LicenseRef-SQLite-Public-Domain",
                        "license_files": [
                            item
                            for item in entry_license_files(
                                entries,
                                "native-runtime",
                                "python-build-standalone-cpython",
                            )
                            if Path(item["path"]).name == "LICENSE.sqlite.txt"
                        ],
                        "name": "SQLite",
                        "source": "https://www.sqlite.org/2026/sqlite-src-3550000.zip",
                        "version": "3.55.0",
                    },
                ],
                "ecosystem": "bundled-native",
                "license": "BSD-3-Clause",
                "license_files": (
                    entry_license_files(entries, "python", "sqlcipher3-wheels")
                    + native_override_files(
                        output, "sqlcipher", ("sqlcipher-LICENSE.txt",)
                    )
                ),
                "name": "SQLCipher Community Edition",
                "scope": "base-static-extension",
                "source": "https://github.com/sqlcipher/sqlcipher/tree/v4.22.0",
                "system_dependencies": [
                    {
                        "artifact_reference": "/usr/lib/libSystem.B.dylib",
                        "distributed": False,
                        "name": "Apple CommonCrypto",
                        "source": (
                            "https://developer.apple.com/library/archive/"
                            "documentation/System/Conceptual/ManPages_iPhoneOS/"
                            "man3/CC_crypto.3cc.html"
                        ),
                        "version": "macOS 14+ system library",
                    },
                    {
                        "artifact_reference": (
                            "/System/Library/Frameworks/CoreFoundation.framework/"
                            "Versions/A/CoreFoundation"
                        ),
                        "distributed": False,
                        "name": "Apple CoreFoundation",
                        "source": "https://developer.apple.com/documentation/corefoundation",
                        "version": "macOS 14+ system framework",
                    },
                    {
                        "artifact_reference": (
                            "/System/Library/Frameworks/Security.framework/"
                            "Versions/A/Security"
                        ),
                        "distributed": False,
                        "name": "Apple Security",
                        "source": "https://developer.apple.com/documentation/security",
                        "version": "macOS 14+ system framework",
                    },
                ],
                "version": "4.22.0",
            },
        ]
    return [
        {
            "ecosystem": "bundled-native",
            "license": "MIT",
            "license_files": (
                entry_license_files(entries, "python", "pycares")
                + native_override_files(
                    output, "c-ares", ("c-ares-LICENSE.md",)
                )
            ),
            "name": "c-ares",
            "scope": "optional-static-extension",
            "source": "https://github.com/c-ares/c-ares/tree/v1.34.5",
            "version": "1.34.5",
        },
        {
            "ecosystem": "bundled-native",
            "license": "MIT",
            "license_files": (
                entry_license_files(entries, "python", "aiohttp")
                + native_override_files(
                    output, "llhttp", ("llhttp-LICENSE-MIT",)
                )
            ),
            "name": "llhttp",
            "scope": "optional-static-extension",
            "source": (
                "https://github.com/nodejs/llhttp/tree/"
                "01e105a30fd06e248bc8ac73c4adb34a63d4114a"
            ),
            "version": "9.4.2 (aiohttp 3.14.5 submodule 01e105a30fd06e248bc8ac73c4adb34a63d4114a)",
        },
    ]


def bundled_items(entry: dict):
    yield entry
    for field in ("statically_linked_components", "bundled_components"):
        for component in entry.get(field, []):
            yield from bundled_items(component)


def check_policy(target: str, entries: list[dict]) -> list[dict[str, str]]:
    reviewed = []
    for entry in entries:
        for item in bundled_items(entry):
            item["license"] = normalized_license(
                item["name"], item["license"], entry["ecosystem"]
            )
        if entry.get("distributed") is False:
            continue
        for item in bundled_items(entry):
            if item.get("distributed") is False:
                continue
            pair = (canonical(item["name"]), item["license"])
            if pair in CUSTOM_LICENSE_EXCEPTIONS[target]:
                continue
            if license_ids(item["license"]) <= PERMISSIVE_LICENSES:
                continue
            if pair not in ACCEPTED_REVIEW_LICENSES[target]:
                raise SystemExit(f"unaccepted license in {target}: {pair}")
            reviewed.append(
                {
                    "decision": "owner-approved for Syncbox v1 distribution",
                    "license": item["license"],
                    "name": item["name"],
                }
            )
    expected = ACCEPTED_REVIEW_LICENSES[target]
    actual = {(canonical(item["name"]), item["license"]) for item in reviewed}
    missing = expected - actual
    if missing:
        raise SystemExit(f"accepted review licenses are absent from {target}: {sorted(missing)}")
    return sorted(reviewed, key=lambda item: (item["name"].lower(), item["license"]))


def notice(target: str, entries: list[dict], reviewed: list[dict]) -> str:
    lines = [
        f"Syncbox {target} distribution third-party notices",
        "",
        "This reviewed inventory records the exact dependency versions and source",
        "locations used for the release. The accompanying license files preserve",
        "upstream notices. This evidence does not constitute legal advice or a claim",
        "of compliance beyond the material included here.",
        "",
        "Owner-approved review licenses",
        "",
    ]
    lines.extend(
        f"- {item['name']}: {item['license']} ({item['decision']})" for item in reviewed
    )
    lines.extend(["", "Dependency inventory", ""])
    for entry in sorted(entries, key=lambda item: (item["ecosystem"], item["name"].lower(), item["version"])):
        lines.append(
            f"- [{entry['ecosystem']}] {entry['name']} {entry['version']} — "
            f"{entry['license']} — {entry['source']}"
        )
        for component in list(bundled_items(entry))[1:]:
            lines.append(
                f"  - {component['name']} {component['version']} — "
                f"{component['license']} — {component['source']}"
            )
    if target == "optional":
        lines.extend(
            [
                "",
                "Required binary attribution",
                "",
                "This software is based in part on the work of the Independent JPEG Group.",
            ]
        )
    lines.extend(
        [
            "",
            "Copyleft source availability",
            "",
        "The machine-readable inventory records the source URL and immutable hash",
        "or commit for each locked Python package. This includes mutagen and, in",
        "the optional distribution, deezer-py and streamrip. The streamrip source",
        "is pinned to commit 189acda489927719aa8591f6acdd7d67aecf929b.",
        "The publisher must retain these exact sources and make them available for",
        "as long as the corresponding binaries are offered; source requests may be",
        "made through https://github.com/Adridot/syncbox/issues.",
            "",
        ]
    )
    return "\n".join(lines)


def project_assets(target: str) -> list[dict[str, str]]:
    if target == "optional":
        return []
    return [
        {
            "artifact_path": artifact_path,
            "embedding": embedding,
            "license": "MIT",
            "provenance": "owner-confirmed original Syncbox project asset",
            "sha256": sha256(REPO / source_path),
            "source": (
                "https://github.com/Adridot/syncbox/blob/v0.2.2/" + source_path
            ),
            "source_path": source_path,
        }
        for source_path, artifact_path, embedding in PROJECT_ASSET_SPECS
    ]


def generate(root: Path) -> None:
    base = root / "base"
    optional = root / "optional"
    base.mkdir(parents=True)
    optional.mkdir(parents=True)
    shutil.copyfile(REPO / "LICENSE", base / "LICENSE")
    shutil.copyfile(REPO / "LICENSE", optional / "LICENSE")

    versions = json.loads((REPO / "release-build.json").read_text())
    base_site = next((REPO / "sidecar/.venv/lib").glob("python*/site-packages"))
    optional_site = next(
        (REPO / "optional-component/.venv/lib").glob("python*/site-packages")
    )
    base_entries = python_inventory(
        "base",
        base,
        REPO / "sidecar/uv.lock",
        "syncbox",
        versions["base_python"]["python"],
        base_site,
    )
    base_entries += build_runtime_entries("base", base, base_site)
    base_entries += node_inventory(base)
    base_entries += rust_inventory(base)
    base_entries += native_entries("base", base, base_entries)
    optional_entries = python_inventory(
        "optional",
        optional,
        REPO / "optional-component/uv.lock",
        "syncbox-deezer-component",
        versions["optional_python"]["python"],
        optional_site,
    )
    optional_entries += build_runtime_entries("optional", optional, optional_site)
    optional_entries += native_entries("optional", optional, optional_entries)

    for target, destination, entries in (
        ("base", base, base_entries),
        ("optional", optional, optional_entries),
    ):
        reviewed = check_policy(target, entries)
        inventory = {
            "artifact": target,
            "artifact_version": json.loads((REPO / "ui/package.json").read_text())[
                "version"
            ],
            "entries": sorted(
                entries,
                key=lambda item: (
                    item["ecosystem"],
                    item["name"].lower(),
                    item["version"],
                ),
            ),
            "inputs": {
                "cargo_lock_sha256": sha256(REPO / "shell/src-tauri/Cargo.lock")
                if target == "base"
                else None,
                "pnpm_lock_sha256": sha256(REPO / "pnpm-lock.yaml")
                if target == "base"
                else None,
                "python_lock_sha256": sha256(
                    REPO
                    / (
                        "sidecar/uv.lock"
                        if target == "base"
                        else "optional-component/uv.lock"
                    )
                ),
                "release_build_sha256": sha256(REPO / "release-build.json"),
            },
            "project": {
                "assets": project_assets(target),
                "license": "MIT",
                "license_sha256": sha256(destination / "LICENSE"),
                "name": "Syncbox",
                "source": "https://github.com/Adridot/syncbox",
            },
            "reviewed_licenses": reviewed,
            "schema": 1,
        }
        (destination / "dependency-inventory.json").write_text(
            json.dumps(inventory, indent=2, sort_keys=True) + "\n"
        )
        (destination / "THIRD_PARTY_NOTICES.txt").write_text(
            notice(target, entries, reviewed)
        )


def _is_text(path: Path, root: Path) -> bool:
    return "texts" in path.relative_to(root).parts


def compare(expected: Path, actual: Path) -> None:
    """Committed material is the inventory, notices and LICENSE; every text is
    pinned by sha256 inside the inventory, so texts themselves are not compared."""
    expected_files = {
        path.relative_to(expected): sha256(path)
        for path in expected.rglob("*")
        if path.is_file() and not _is_text(path, expected)
    }
    actual_files = {
        path.relative_to(actual): sha256(path)
        for path in actual.rglob("*")
        if path.is_file() and not _is_text(path, actual)
    }
    if expected_files != actual_files:
        raise SystemExit("release license material is stale")


def materialize_texts(generated: Path, output: Path) -> None:
    """Texts are not committed: write the freshly generated ones next to the
    committed inventory so the PyInstaller specs can bundle them."""
    for lane in ("base", "optional"):
        target = output / lane / "texts"
        if target.exists():
            shutil.rmtree(target)
        shutil.copytree(generated / lane / "texts", target)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="syncbox-licenses-") as raw:
        generated = Path(raw) / "licenses"
        generate(generated)
        if args.check:
            compare(OUTPUT, generated)
            materialize_texts(generated, OUTPUT)
        else:
            OUTPUT.parent.mkdir(parents=True, exist_ok=True)
            if OUTPUT.exists():
                shutil.rmtree(OUTPUT)
            shutil.copytree(generated, OUTPUT)
    print("release license material is current")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
