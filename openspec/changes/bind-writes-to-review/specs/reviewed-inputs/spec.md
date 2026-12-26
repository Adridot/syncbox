# Spec Delta

## Purpose

Keep confirmations tied to the recordings and data files the user reviewed, even when another operation changes them.

## ADDED Requirements

### Requirement: A confirmation identifies each recording

A library or event write SHALL reject the plan before backup if a selected recording or its file has been replaced since review. The user must review the change before confirming again.

#### Scenario: An ID now refers to a different recording
- **WHEN** another recording takes a reviewed Rekordbox content ID and needs the same tags
- **THEN** the whole plan is refused with `stale_snapshot` and no tags are written

#### Scenario: The name of the file stays the same
- **WHEN** a linked or staged file is replaced at the same path
- **THEN** the review identifies the changed track and confirmation requires a new plan

#### Scenario: An unrelated track changes
- **WHEN** a track outside the plan changes and all reviewed tracks and tags are unchanged
- **THEN** the review still authorizes the selected tracks

### Requirement: A complete import uses the reviewed file

The system SHALL require the fingerprint from inspection and verify the bytes to be imported before replacing the live database.

#### Scenario: Another export has the same counts
- **WHEN** a different valid export replaces the inspected file at the same path with the same counts
- **THEN** import is refused and the current data and connection remain intact

#### Scenario: No inspection
- **WHEN** an import request contains only the path to a valid export
- **THEN** no data is replaced

### Requirement: An interrupted write survives a concurrent import

A complete import SHALL preserve any unresolved recovery journal that appears while the export is being read.

#### Scenario: A write is interrupted during validation
- **WHEN** the database needs recovery after the import starts and before it takes the write lock
- **THEN** the import fails with `link_recovery_required` and the journal remains available
