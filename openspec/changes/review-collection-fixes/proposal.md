## Why

The checks of the collection wrote to Rekordbox in one press. A merge said nothing of the playlists it moved, and tags were written on a list that could be out of date. With a drive unplugged, its files looked lost: each one could be removed, and a backup folder would have been created in the wrong place.

## What Changes

- Show one group of duplicates at a time, copies side by side, starting with the first that can be merged.
- Review a merge, tags or title fixes in a side panel before the write. Write that plan or nothing.
- Name the unplugged drives, and never take their files for lost ones.
- Refuse every write of the collection while the music folder is not there.
- **BREAKING** `POST /api/untagged/tag` needs the `fingerprint` that `GET /api/untagged` now gives.

## Capabilities

### New Capabilities

- `collection-review` covers the comparison of copies, the reviews and the unplugged drives.

## Impact

No migration. The snapshot of the collection gains the playlists of each track, with its positions.
