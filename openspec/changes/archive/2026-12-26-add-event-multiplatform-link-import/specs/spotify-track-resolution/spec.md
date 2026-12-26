## MODIFIED Requirements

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
