## Context

The Python sidecar owns SQLite connections and performs exclusive Rekordbox writes. Network work may finish after a local change. A database fingerprint alone cannot detect an unplugged volume.

## Goals / Non-Goals

Preserve user choices, recover interrupted operations and keep existing clients working during the local redesign. This change excludes visual redesign, remote release, live database repair and new providers.

## Decisions

- Bound sequential connection attempts and classify errors at the transport boundary. This keeps the shared HTTPS client and its existing address checks.
- Protect recovery before opening databases. Invalidate stale connections and preserve the recovery journal on refusal. Verify backup contents before reporting them as checked.
- Release the app lock during network I/O and validate identity and freshness before publishing. Use a single transaction per source, so independent successes survive another source failing.
- Reject contradictory evidence before accepting high scores. Keep the existing confidence thresholds while excluding empty comparisons and unavailable files.

- Preserve all audio on duplicate resolution. Transfer each playlist position in place and require the copy with cue points to survive.
- Preserve the 0.10.0 occupied retention buckets. Defer cleanup until both database writes and any required file work succeed.
- Persist the path and digest of an explicit library selection using additive migration 0015. Check the original file at application time.

## Risks / Trade-offs

- A stricter match can require manual selection. Keep the original recording metadata and preserve existing explicit choices.
- Independent files and databases can fail at different stages. Guard and test recovery using disposable copies, and leave the prior state recoverable.

## Migration Plan

Keep the existing migration sequence and record a new coherent pre-upgrade snapshot for each attempt. Rehearse rollback and re-upgrade using temporary SQLite data. Release validation of Rekordbox writes requires a disposable collection fixture.
