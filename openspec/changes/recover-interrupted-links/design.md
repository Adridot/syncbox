## Context

The owner permits automatic repair only when the collection proves the result. The application and collection have independent connections. A pyrekordbox commit can raise after the SQL transaction is durable.

## Goals / Non-Goals

Restore the affected Syncbox references once. Keep backups accessible. Do not write to the collection, XML or audio during recovery. Existing restore and event-deletion journals keep their separate roles.

## Decisions

- Store one pending operation inside the Syncbox database after the pre-write backup. Commit the intent independently of the local updates.
- Capture the expected collection rows from the writer session just before SQL commit. Compare against a fresh read-only transaction during recovery. Bind the evidence to the database, affected local records, file identities and membership rows.
- Delete the pending record in the same transaction that publishes the local changes. Keep it when evidence is unavailable or divergent.
- Expose the pending state, the operation, the reason it is blocked and a retry operation. Allow an explicit restore from a verified backup.
- Let the user settle an operation that cannot be proven, instead of forcing a restore that loses later Rekordbox edits. The engine reads the current state; the user only confirms the identity of each track. A proof always wins over an answer.
- Ignore the device number when comparing identities: macOS gives a replugged volume another one. The inode, size, times and content evidence still have to match.

## Risks / Trade-offs

A concurrent external edit or a replaced drive can require manual review. Anonymous operational status must suffice for diagnosis. A synthetic collection cannot certify proprietary database behavior.

## Migration Plan

Add an empty single-row journal in migration 0016. Keep the existing pre-upgrade snapshot process. Rehearse upgrades and recovery on disposable copies.
