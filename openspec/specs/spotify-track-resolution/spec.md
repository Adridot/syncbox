# spotify-track-resolution

## Purpose

One shared Spotify track-metadata resolver turns Spotify track ids into title/artist for every consumer (Prestations history, event track addition), with a graceful anonymous fallback when no Spotify session exists.

## Requirements

### Requirement: Single resolution ladder shared by all consumers

The shared resolver SHALL return Spotify titles and artists, plus duration and ISRC when supplied. It SHALL use supported authenticated endpoints, including individual requests when batches are unavailable. Work and concurrency SHALL be bounded. Without a session or on API failure it SHALL use anonymous oEmbed for a bounded set of unresolved IDs (titles only). Failures SHALL preserve results and leave unresolved IDs for retry without raising. Spotify-to-Deezer acquisition SHALL remain unchanged.

#### Scenario: Connected session
- **WHEN** multiple distinct ids need resolution and a Spotify session exists
- **THEN** the resolver uses supported authenticated endpoints with bounded concurrency and returns the metadata available for the found ids

#### Scenario: Batch retrieval unavailable
- **WHEN** Spotify's access mode does not support the multiple-track endpoint
- **THEN** authenticated individual track resolution remains available instead of losing artist and ISRC solely because batch retrieval is unavailable

#### Scenario: No session
- **WHEN** ids need resolution and no Spotify session exists
- **THEN** the resolver returns titles from the anonymous oEmbed endpoint for a bounded batch, leaving other ids unresolved for a later refresh

#### Scenario: Partial authenticated failure
- **WHEN** some authenticated requests succeed and a later request fails or is rate-limited
- **THEN** successful metadata is retained, retries respect the provider's guidance without blocking unrelated requests, and fallback work remains bounded

#### Scenario: Offline
- **WHEN** the network is unavailable
- **THEN** the resolver returns what it has, possibly nothing, without raising, and the caller's flow continues

### Requirement: Prestations history keeps its resolution behavior through the shared resolver
Play-history rows with a Spotify track id and incomplete title/artist SHALL be filled by the shared resolver on refresh, preserving today's behavior: API resolution completes artist-less oEmbed rows later, and unresolved rows retry on subsequent refreshes.

#### Scenario: History refresh with pending Spotify plays
- **WHEN** a history refresh runs with plays whose title or artist is null
- **THEN** resolved values are persisted to those plays exactly as before the refactor

### Requirement: Event track addition uses the shared resolver
Adding an event track by Spotify id SHALL obtain its metadata through the shared resolver, gaining the anonymous fallback: without a Spotify session, the track SHALL still be added with its oEmbed title instead of failing.

#### Scenario: Add by id without a session
- **WHEN** a user adds an event track by Spotify link while not connected to Spotify
- **THEN** the track is created with the anonymously resolved title (artist may be empty) instead of an error

### Requirement: One canonical streaming-prefix definition
The `spotify:track:` prefix and id extraction SHALL be defined exactly once in the sidecar and reused by every site that detects or parses streaming references.

#### Scenario: Prefix audit
- **WHEN** searching the sidecar source for the `spotify:track:` literal
- **THEN** it appears only at the single canonical definition site (tests excepted)
