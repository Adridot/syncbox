## ADDED Requirements

### Requirement: An export is reviewed before it is written
The system SHALL show the folder, the name, the number of tracks, the repeats and what stays out before an export, and SHALL write that plan only.

#### Scenario: The plan changed
- **WHEN** the set or the collection differs from the reviewed plan at confirmation
- **THEN** nothing is written, the differences are shown, and a new agreement is needed

#### Scenario: Rekordbox is open
- **WHEN** Rekordbox runs
- **THEN** the plan can be read and cannot be written

### Requirement: The playlist follows the set
The playlist SHALL hold the plays in their order, repeats included. A play whose file is gone SHALL go in as a Spotify reference when one is known, and stay out otherwise.

#### Scenario: A track played twice
- **WHEN** a set of 18 plays holds the same track twice and one track that left the collection
- **THEN** the playlist holds 17 entries, the repeated track at both of its places

### Requirement: An interrupted export is settled without a second one
When the answer of an export is lost, the system SHALL say that its outcome is unknown, then tell whether the playlist exists once the engine answers. It SHALL NOT send the export again by itself.

#### Scenario: Cut after the write
- **WHEN** the engine stops after the write and comes back
- **THEN** the playlist is announced as created and exists once
