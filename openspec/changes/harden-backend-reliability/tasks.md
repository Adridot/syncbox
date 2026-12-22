## 1. Provider fallback

- [x] 1.1 Integrate PR 75 and test socket creation, shared deadlines and authorization failures.

## 2. Collection safety

- [x] 2.1 Test and guard recovery, restore, inventory, migration snapshots and retention on failure.
- [x] 2.2 Protect duplicate groups, files, playlist order and streaming references with regression tests.

## 3. Synchronization and matching

- [x] 3.1 Test stale results, account changes, partial sync and atomic source and tag updates.
- [x] 3.2 Bound retries and verify quota behavior using a fake transport.
- [x] 3.3 Test matching, manual selection, reuse, playable files and event identity through application.

## 4. Integration

- [x] 4.1 Run the offline acceptance checks, full available test suites, type checks and OpenSpec validation. Document any missing fixtures.

## Validation record

- Python sidecar suite completed with 914 passes and 11 skips. The private Rekordbox collection and the retained-track migration fixtures are absent. The three adapted lifecycle scenarios also passed a separate synthetic SQLite rehearsal. This does not cover the encrypted collection or pyrekordbox XML rewriting.
- The independent offline review and PR regression checks passed all 37 cases. The web audio component passed 35 tests. The UI passed 132 tests, type checking and the production build.
- The locked shell check, dependency lock checks, release license checks, Ruff on changed Python files and strict validation of this change passed.
- No live Spotify calls or live Rekordbox writes were used for acceptance. A release still needs the private fixture run described in `sidecar/tests/testdata/README.md`.
