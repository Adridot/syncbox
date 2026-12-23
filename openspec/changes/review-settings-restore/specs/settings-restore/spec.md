## ADDED Requirements

### Requirement: A backup says what is known of it
The system SHALL tell a backup that was not verified from one that was, and from a damaged one, one of a newer version, and one without proof. It SHALL offer to go back only to a backup whose contents can be proven.

#### Scenario: Damage that keeps the size
- **WHEN** a file of a backup was changed without changing its size
- **THEN** the list says that it is not verified, and the full check says that it is damaged and offers no restore

#### Scenario: Damage after a check
- **WHEN** a verified backup loses a file
- **THEN** the list says that it is damaged

#### Scenario: An old copy
- **WHEN** a backup has no manifest, or no Syncbox database
- **THEN** it is listed without proof, and cannot be chosen

#### Scenario: A file left by macOS
- **WHEN** a `.DS_Store` or a `._*` file appears in a backup
- **THEN** the backup is still verified

#### Scenario: The disk stops answering
- **WHEN** the drive leaves during a full check
- **THEN** the backup is not called damaged, and can be checked again

#### Scenario: The music folder is not there
- **WHEN** the backups are listed, checked or restored
- **THEN** the drive is asked for, no backup is called damaged or absent, and no folder is created

### Requirement: A restore is reviewed
Before a restore the system SHALL read the backup in full, compare the tracks, playlists, events, followed playlists and performances of now with those of then, and say that audio files are not restored. It SHALL save the present state first.

#### Scenario: Three tracks less
- **WHEN** the backup holds 241 tracks and the collection 244
- **THEN** both counts are shown before the button to confirm

#### Scenario: Same count, other tracks
- **WHEN** both hold 1515 tracks and 106 of them differ
- **THEN** the review says that 106 tracks are not the same

#### Scenario: Another music folder since
- **WHEN** the music folder was changed after the backup
- **THEN** the restore succeeds and the folders of this computer stay as they are

#### Scenario: Cut halfway, then used
- **WHEN** a restore is cut, Rekordbox writes to its database, and Syncbox starts again
- **THEN** what Rekordbox wrote is backed up before the restore is finished

#### Scenario: The answer is lost
- **WHEN** the engine stops during the restore
- **THEN** the outcome is said to be unknown, then read from Rekordbox, and nothing is sent again by itself

#### Scenario: Rekordbox was already in that state
- **WHEN** the answer is lost and the backup was identical to the present collection
- **THEN** the system says that it cannot tell

#### Scenario: Someone wrote since
- **WHEN** the answer is lost, and Rekordbox is neither in the state of before nor in that of the backup
- **THEN** the system says that it cannot tell, and never that nothing was changed

### Requirement: An import is reviewed
The system SHALL compare the data of an import with the present data before replacing it, and SHALL say where the replaced data is kept.

#### Scenario: A file of a newer version
- **WHEN** the chosen file comes from a newer Syncbox
- **THEN** it is refused with that reason, and nothing changes

### Requirement: Lists are reached in one press
The lists of events, sets and followed playlists SHALL each be one Tab stop, on the open item. The arrows, Home and End SHALL move the focus without opening anything.

#### Scenario: Return opens
- **WHEN** the focus moved two playlists down and Return is pressed
- **THEN** that playlist opens
