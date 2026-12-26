# sidecar — Python domain engine

All of Syncbox's domain logic lives here: Spotify sync, matching, events,
performances, the checks of the collection (duplicates, missing files, tracks
without a tag, titles), backups. It is a Starlette app served by uvicorn on
`127.0.0.1:8766` (REST + one SSE job stream), spawned and supervised by the
Tauri shell. Spotify PKCE uses a
separate access-log-free listener on the exact
`http://127.0.0.1:8765/callback`; it exists only during an authorization
attempt and closes after a terminal response, timeout, disconnect, or process
shutdown.

- Entry point: [src/syncbox/__main__.py](src/syncbox/__main__.py) (composition
  root, `python -m syncbox`).
- Every `master.db` mutation goes through the unit-of-work in
  [src/syncbox/safety/](src/syncbox/safety/) — Rekordbox-closed guard,
  timestamped backup, freshness fingerprint, soft-delete discipline.
- Rekordbox writes: [src/syncbox/rb_write.py](src/syncbox/rb_write.py)
  (pyrekordbox; also maintains `masterPlaylists6.xml`).
- One lock guards the app database and the snapshot of the collection. Network
  requests and downloads never run while holding it: the interface stays
  responsive during a sync.
- The log records every write request with its status and duration, and any
  request slower than half a second.
- App DB migrations: plain SQL in
  [src/syncbox/migrations/](src/syncbox/migrations/), applied via
  `PRAGMA user_version`.

```sh
uv lock --check
uv sync --locked --managed-python             # exact Python environment
uv run --locked --managed-python pytest -q -rs
PYTHONPATH=src uv run --locked --managed-python python -m syncbox
uv run --locked --managed-python pyinstaller --noconfirm --clean sidecar.spec
```

`python -m syncbox` uses your real data unless `SYNCBOX_DATA_DIR` names another
folder: see [CONTRIBUTING.md](../CONTRIBUTING.md#dev-loop-and-tests).

`.python-version` selects the exact Python and `uv.lock` records the complete
runtime and development dependency graph. The PyInstaller spec emits an arm64
onedir at `dist/syncbox-sidecar/`. Validate the frozen native dependency set
without creating application data:

```sh
dist/syncbox-sidecar/syncbox-sidecar --packaging-check
```

That check imports the packaged CA bundle, the tag reader, the Rekordbox
reader, Trash integration, and the local SQLCipher CommonCrypto extension,
then opens an in-memory encrypted database and reports the provider/status.
The release scanner in `scripts/run_phase6_packaging.py`
performs the complementary app-tree, lock, license, architecture, signature,
secret, and archive checks.

The [history export and restore test](tests/test_history_export.py) creates its
own encrypted collection in a temporary directory. See the [Rekordbox QA
record](../docs/QA_REKORDBOX.md) for the separate checks in Rekordbox.

Tests that rely on the shared collection skip unless
`sidecar/tests/testdata/master.db` exists. Make one of made-up tracks, as CI does:
`PYTHONPATH=src uv run python tests/make_collection.py`. A copy of a real one
works too ([guide](tests/testdata/README.md)).
