## Purpose

Protect recoverable library state before and after a write, including a restart during a restore.

## ADDED Requirements

### Requirement: Recovery preserves exclusive ownership

A restore SHALL wait until the collection is closed and Syncbox owns the instance. The restored data SHALL become the only live data for background jobs. A failed write SHALL preserve previous recovery points. Every upgrade SHALL preserve its own starting state.

#### Scenario: An interrupted restore restarts while Rekordbox is open

- **WHEN** a pending restore is discovered with Rekordbox running
- **THEN** the journal and live files remain unchanged until recovery can safely proceed

#### Scenario: A worker claims work after restoration

- **WHEN** a new acquisition is queued after restoration
- **THEN** a worker sees the newly restored database and processes the job once

### Requirement: Collection cleanup protects playable content

A duplicate operation SHALL reject incompatible evidence, preserve ordered memberships and keep every audio file in place. A streaming reference SHALL be excluded from untagged removal.

#### Scenario: A keeper disappears

- **WHEN** the keeper disappears between inspection and confirmation
- **THEN** the remaining audio is preserved

#### Scenario: A membership changes

- **WHEN** a keeper replaces a different track in an ordered playlist
- **THEN** the original position is preserved

### Requirement: Recovery points survive failed operations

The system SHALL keep the occupied hourly, daily, weekly and monthly buckets from 0.10.0. Rotation SHALL only occur after successful completion.

#### Scenario: An application update fails after a collection write

- **WHEN** a collection commit succeeds and the related application update fails
- **THEN** all previous recovery points remain available

#### Scenario: An export cannot finish

- **WHEN** preparing a replacement export fails before publication
- **THEN** the previous copy remains intact and the partial file is removed

#### Scenario: The backup contains an incompatible application schema

- **WHEN** a verified file inventory contains a database that cannot migrate to the canonical schema
- **THEN** the restore stops before replacing either live database
