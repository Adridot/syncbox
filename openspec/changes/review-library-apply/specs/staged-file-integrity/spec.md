## ADDED Requirements

### Requirement: A library import without its drive changes no track
A library import SHALL be refused while the storage root or the Rekordbox database is unavailable. No track SHALL be reclassified.

#### Scenario: The drive is unplugged
- **WHEN** a library import is requested without the storage drive
- **THEN** it is refused and every track keeps its state
