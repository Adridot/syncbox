## 1. Durability

- [x] 1.1 Reproduce an interruption across separate databases and add the durable journal.
- [x] 1.2 Bind the journal to the actual SQL commit and verify collection evidence.
- [x] 1.3 Apply local changes once and reject inconsistent state.

## 2. Integration

- [x] 2.1 Guard startup, writes, readers that publish results and background jobs.
- [x] 2.2 Cover rollback, commit, partial failure, repeated recovery and synthetic collection workflows.
- [x] 2.3 Document recovery and run available validation.

## Validation

- The offline sidecar suite passed 969 tests. Eleven gated cases require private Rekordbox fixtures.
- Eight subprocess stops covered library and event application on either side of a driver commit with plain SQLite and SQLCipher in WAL mode. Recovery preserved the collection bytes and the encrypted WAL. Separate tests exercised pyrekordbox's own commit and update sequence on a disposable collection.
- The independent audit and PR checks passed 37 tests. The UI passed 132 tests, type checking and the production build. The web audio component passed 35 tests with the existing native tools. Locked Cargo checking, Python lock checks and lint on changed Python files passed.
- These tests cover process termination around commit. They do not simulate device failure during a page write or replace the private collection rehearsal.
