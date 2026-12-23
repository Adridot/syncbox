## ADDED Requirements

### Requirement: Copies are compared, and the merge is reviewed
The system SHALL show the copies of one group side by side, starting with the first group that can be merged. Before a merge it SHALL show the copy that stays, its cue points, the tags it gains, each playlist position it takes, and the files that stay in place.

#### Scenario: A copy that is twice in a playlist
- **WHEN** copy B is at positions 3 and 8 of Club and copy A, at position 2, is kept
- **THEN** the review says so, and after the merge copy A is at positions 2, 3 and 8

#### Scenario: Several copies have cue points
- **WHEN** two copies of a group have cue points
- **THEN** the merge is blocked with the reason, and the engine refuses it as well

#### Scenario: The merge becomes impossible during its review
- **WHEN** another copy is chosen, or a replaced copy gained cue points
- **THEN** the review gives the reason, and has no button to confirm

#### Scenario: A replaced copy is out of reach
- **WHEN** the file of a replaced copy is on a drive that is not plugged in
- **THEN** the review says so next to its path

### Requirement: Only the reviewed plan is written
Merges, tags and title fixes SHALL be shown before the write. The engine SHALL refuse a plan when the collection changed since it was read.

#### Scenario: The collection changed
- **WHEN** a track of the plan was given a tag in Rekordbox since
- **THEN** nothing is written, no backup is made, the track is named, and a new agreement is needed

#### Scenario: The answer is lost
- **WHEN** the engine stops during the write
- **THEN** the outcome is said to be unknown, then read from the collection, and nothing is sent again by itself

#### Scenario: Something is changed during the write
- **WHEN** the plan is on its way
- **THEN** its choices cannot be changed, and nothing says that it was not written

### Requirement: An unplugged drive costs nothing
The system SHALL tell files on an unplugged drive apart from lost files, and name the drive. It SHALL refuse to remove or download them. Every write of the collection SHALL be refused while the music folder is not there.

#### Scenario: Another drive is unplugged
- **WHEN** the file of a track is on a drive that is not plugged in
- **THEN** the drive is named, the track is not counted as missing, and it cannot be removed, from the tracks without a tag either

#### Scenario: A file cannot be read
- **WHEN** the drive is there, and reading the file fails with anything else than "not found"
- **THEN** it is not counted as missing, and can be neither removed nor downloaded

#### Scenario: The music folder is not there
- **WHEN** any write of the collection is asked for, a download that replaces a file included
- **THEN** it is refused, and no folder is created in its place

#### Scenario: The file is back
- **WHEN** a removal or a replacement is asked for a file that came back
- **THEN** it is refused
