# Spotify artwork

## Purpose

Syncbox retrieves missing covers within the user's Spotify quota and removes the stored addresses when the user disconnects.

## ADDED Requirements

### Requirement: Disconnect clears Spotify artwork
Disconnect SHALL remove Spotify cover URLs from the live database even when recovery must retain playlist and event records. It SHALL preserve Deezer artwork.

#### Scenario: An interrupted write cannot be verified
- **WHEN** the user disconnects with an unresolved write
- **THEN** followed sources, library tracks, event tracks, plays and saved import entries contain no Spotify artwork URLs
- **AND** recovery can still use the same journal, track identities and import references

### Requirement: Background cover requests respect cancellation and pacing
Syncbox SHALL pause before every background playlist page and track request. It SHALL stop requesting covers after shutdown or session invalidation and discard responses from obsolete sessions.

#### Scenario: Shutdown during pagination
- **WHEN** the app begins to close while the second of three pages is in flight
- **THEN** two pauses and two page requests occur and the third page is skipped

#### Scenario: Disconnect during a request
- **WHEN** a background response arrives after disconnect
- **THEN** no artwork from that response is stored and the run issues no further requests

### Requirement: Missing track covers use bounded batches
Syncbox SHALL group remaining distinct track IDs into requests of at most 100. It SHALL keep completed work on rate limits and leave unavailable tracks without a cover.

#### Scenario: Large history
- **WHEN** 1,000 distinct tracks need covers outside playlists and Spotify accepts the batches
- **THEN** the background search sends ten track requests

#### Scenario: Missing album
- **WHEN** Spotify returns an unavailable track between two available tracks
- **THEN** each available track receives its own validated cover and the unavailable track remains unchanged

#### Scenario: Rate limit
- **WHEN** Spotify returns HTTP 429 on a later request
- **THEN** the run stops, honors the shared cooldown and preserves the covers already stored
