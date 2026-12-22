## Why

A disappearing drive, an interrupted restore or an out-of-order provider reply can silently invalidate an operation. The local redesign introduces new write and reuse paths that must obey the same safety checks as the 0.10.0 release.

## What Changes

- Integrate PR #75 with bounded fallback and correct authorization failure reporting.
- Guard destructive operations and restore, preserve recovery copies and verify backup inventory.
- Reject stale sync results, make per-source updates atomic and expose partial outcomes.
- Preserve the selected recording through matching, acquisition and application.

## Capabilities

### New Capabilities

- `collection-recovery` protects library files, playlist positions and recoverable database state.
- `provider-operations` defines connection budgets, sync ownership and honest completion reporting.
- `recording-selection` defines explicit choices and contradictory identity evidence.

### Modified Capabilities

- `reconcile-stale-library-matches` distinguishes unavailable manual choices from automatic links.

## Impact

The Python sidecar, related API contracts, tests and operational documentation change. No new service, live data migration or distribution is triggered by this development work.
