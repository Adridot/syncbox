## MODIFIED Requirements

### Requirement: The workspace header stays visible while the tracklist scrolls
The header of the selected set (name, date, times, star and menu) and the bar under the list (export, notices) SHALL remain visible while the tracklist scrolls between them.

#### Scenario: Exporting after scrolling deep into a tracklist
- **WHEN** the user has scrolled to the bottom of a long tracklist
- **THEN** the name, the star, the menu and the export are visible and operable without scrolling back up

## ADDED Requirements

### Requirement: Short sets stay within reach
The list SHALL show sets of 10 tracks or more, and named, starred or live sets of any length. It SHALL say how many sets it leaves out and offer to show them all.

#### Scenario: Looking for a set of 18 tracks
- **WHEN** the list is limited to sets of 25 tracks
- **THEN** it says that shorter sets exist, and one press shows them

### Requirement: Favorites come first
The user SHALL be able to star a set. Starred sets SHALL come before the others, after the one in progress.

#### Scenario: Starring a set
- **WHEN** the user stars a set
- **THEN** it moves to the favorites and is still there after a restart

### Requirement: Live plays do not move what is read
A play that arrives while a set is open SHALL be added at its end without moving the lines in view.

#### Scenario: A play arrives
- **WHEN** the user has scrolled the set in progress and a new play arrives
- **THEN** the lines in view keep their place
