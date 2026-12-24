## Why

Rekordbox and Syncbox commit separately. A crash or an XML error after the collection commit can leave local links behind even though the collection has already changed.

## What Changes

- Record the intended local updates and their evidence before the collection commit.
- Repair only verified local links. Suspend conflicting writes while the outcome is uncertain.
- Exercise interrupted writes against disposable databases, including restart and repeated recovery.

## Capabilities

### New Capabilities

- `interrupted-links` covers duplicate merges, library application and event application.

### Modified Capabilities

None.

## Impact

The Python sidecar, application schema, local status and diagnostic endpoints, operational documentation and tests change. Recovery never replays collection mutations or touches audio.
