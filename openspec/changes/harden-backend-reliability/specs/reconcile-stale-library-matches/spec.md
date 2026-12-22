## MODIFIED Requirements

### Requirement: Stale links use the existing matching policy

The system SHALL re-run the configured ISRC-first and fuzzy matching policy for automatically linked stale rows and unresolved rows without a manual choice, using their stored Spotify title, artist, duration, and ISRC metadata and the current matching thresholds.

#### Scenario: An alternative local candidate matches

- **WHEN** an automatically linked stale row has an eligible alternative that satisfies the configured matching policy
- **THEN** the system sets the row to `matched` with the alternative content identifier, method, and confidence

#### Scenario: Alternative candidates are ambiguous

- **WHEN** the best eligible alternatives for an automatically linked stale row fall within the configured ambiguity margin
- **THEN** the system sets the row to `conflict` using the existing conflict representation

#### Scenario: No alternative candidate matches

- **WHEN** no eligible candidate for an automatically linked stale row reaches the configured matching threshold
- **THEN** the system sets the row to `missing` and clears its stale Rekordbox content identifier and match method

#### Scenario: A manual selection disappears

- **WHEN** the chosen recording is no longer available
- **THEN** the system SHALL require another explicit choice before substituting a different recording

#### Scenario: A missing track joined Rekordbox by another route

- **WHEN** a source is synchronized, its Spotify snapshot is unchanged, and a `missing` row now has an eligible candidate
- **THEN** the system links the row to that candidate

#### Scenario: The user refused every proposed version

- **WHEN** a source is synchronized and a `missing` row was settled by hand with "none of these versions"
- **THEN** the system leaves the row `missing` instead of proposing the same versions again
