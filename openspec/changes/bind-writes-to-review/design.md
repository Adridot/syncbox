# Design

## Context

The review already freezes track IDs, links and tags. Data import checks a single-file SQLite export outside the application lock so a macOS permission prompt can wait safely.

## Goals / Non-Goals

Preserve the existing missing-file rules, explicit paired restore and download guards. Matching, recording reuse and backup formats stay unchanged.

## Decisions

- Return an opaque per-track digest over source metadata, linked recording metadata and file identity. A collection-wide fingerprint would invalidate reviews after unrelated edits. Recheck eligible files before backup and again before tagging.
- Hash a private copy of each export before migration. Inspect and import that copy for each request. Reopening a user-selected path after hashing would allow another file to take its place.
- Check for pending links under the same lock as replacement. Keep this check specific to import so paired restore remains available.

## Risks / Trade-offs

- Reading every audio file in full can stall a large library. Use filesystem identity, size and timestamps for review and retain existing content hashes for explicit selections. Filesystems with coarse timestamps can miss in-place edits.
- A private copy requires temporary space. Clean up after refusal and leave the live connection open until the copy passes all checks.

## Migration Plan

Ship the UI and sidecar together. Older confirmations require a new review. Rolling back both components requires no database changes.
