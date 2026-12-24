## ADDED Requirements

### Requirement: A tag that looks wrong is never sent by itself
The system SHALL hold back a tag that is not the name of its playlist when at least three tracks wait for it, fewer tracks carry it, and most of those that wait share another tag. It SHALL offer to use the shared tag or to keep the one that is set.

#### Scenario: Two playlists with work
- **WHEN** 11 tracks of Disco Club wait for “Disco Club” and 41 tracks of R&B Club wait for “Problème” but carry “R&B”
- **THEN** the review holds the 11 tracks only, and names the 41 others as left out

#### Scenario: Turning to the doubtful playlist
- **WHEN** the user opens R&B Club
- **THEN** the button that reviews the 11 additions is gone

#### Scenario: The tag is kept
- **WHEN** the user keeps the tag that is set
- **THEN** its tracks can be reviewed, and the question is not asked again

#### Scenario: Some of the tracks are dealt with
- **WHEN** the user sets aside one of three doubtful tracks
- **THEN** the two others stay held back until the question is answered

#### Scenario: The collection cannot be read
- **WHEN** most linked tracks of a playlist cannot be read, three at least, and one of its files was downloaded
- **THEN** the file is shown as not verified, and cannot be reviewed

### Requirement: The reviewed tracks are what is written
The system SHALL show the tracks and their tags before the write, count those the filter hides, and send those tracks only. The engine SHALL refuse a plan whose tracks, links, files or tags changed.

#### Scenario: Ticked under a filter
- **WHEN** the user ticks tracks under a filter, scrolls, then searches for something else
- **THEN** the review says how many are out of view, and exactly those tracks are sent

#### Scenario: The plan changed
- **WHEN** a tag was changed, or given in Rekordbox, since the review
- **THEN** nothing is written, no backup is made, the difference is shown, and a new agreement is needed

#### Scenario: The answer is lost
- **WHEN** the engine stops during the write
- **THEN** the outcome is said to be unknown, then read from the collection, and nothing is sent again by itself

#### Scenario: The answer is lost and the collection cannot be read
- **WHEN** the engine is back but the tags cannot be read
- **THEN** the outcome stays unknown, and the user can check again

### Requirement: Each track is told
After a write the system SHALL say of each reviewed track whether it was applied, and what was left out.

#### Scenario: One file is gone
- **WHEN** one of three reviewed tracks lost its file
- **THEN** two are said to be applied, the third is named as not applied and is to be found again

### Requirement: A playlist that cannot be read is named and read alone
The system SHALL name the playlists the last reading could not reach, keep what the others gave, and read only those again.

#### Scenario: One of 17 fails
- **WHEN** Spotify refuses Soul Club and gives the 16 others
- **THEN** the screen says 16 of 17, and its button reads Soul Club only

#### Scenario: What failed concerns every playlist
- **WHEN** several playlists are read again and the network, the session or the quota fails
- **THEN** the reading stops at the first one

### Requirement: No row moves by itself
The order of the rows SHALL change only when the user opens a playlist or a filter, settles a tag, or asks for a reading.

#### Scenario: The daily reading ends
- **WHEN** a reading nobody asked for finds a new track
- **THEN** it is added at the end, and the others stay in place
