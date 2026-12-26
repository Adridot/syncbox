# Proposal

## Why

Disconnect can leave Spotify image URLs in followed sources and import previews during recovery. The background cover search can also send several playlist requests in quick succession and spends a request on every remaining track.

## What Changes

- Remove Spotify artwork from the live database on disconnect, including previews retained during recovery. Preserve Deezer artwork and recovery data.
- Pace each background playlist page and stop issuing requests when the app closes or the session changes.
- Fetch remaining covers in groups of up to 100 tracks with Spotify's Personal API.

## Capabilities

### New Capabilities

- `spotify-artwork` covers the lifetime and background retrieval of Spotify artwork URLs.

### Modified Capabilities

None.

## Impact

Only the sidecar, its tests and documentation change. No new credentials, scopes, dependencies, migrations or changes to Rekordbox writes are needed.
