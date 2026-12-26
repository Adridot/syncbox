# Proposal

## Why

Rekordbox can reuse a content ID and a different export can replace the file at a reviewed path. A write interrupted while an import is being checked can also leave a journal that the import would erase.

## What Changes

- **BREAKING** Library and event confirmations must include the recording identity from the review.
- **BREAKING** A complete data import must include the digest returned by inspection.
- Check for interrupted writes again under the database lock before replacing Syncbox data.

## Capabilities

### New Capabilities

- `reviewed-inputs` binds a confirmation to the recordings or database file the user reviewed.

### Modified Capabilities

None.

## Impact

The Python sidecar and bundled Vue client change together. Existing exports, backup formats and databases remain compatible. No new dependencies.
