## Purpose

Preserve the intended recording and the destination of an event through synchronization and application.

## ADDED Requirements

### Requirement: Evidence agrees before reuse

Automatic reuse SHALL require consistent recording evidence and a usable local file. Explicit file selections SHALL take precedence over a later candidate. Event writes SHALL avoid ambiguous tag destinations.

#### Scenario: A twin appears after manual relinking

- **WHEN** a user selected a file and an entry with the same ISRC becomes available
- **THEN** application retains the selected file or reports it as unavailable

#### Scenario: Conflicting versions

- **WHEN** a radio and an extended mix have contradictory durations
- **THEN** the system does not substitute one automatically for the other
