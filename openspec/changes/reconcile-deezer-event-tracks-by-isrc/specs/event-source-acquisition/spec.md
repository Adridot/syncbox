## MODIFIED Requirements

### Requirement: Direct links retain their exact provider item

Deezer, YouTube and SoundCloud links SHALL acquire the exact item or explain why it remains unresolved. Automatic local reuse SHALL require a valid file with matching provider and item provenance or, failing that, an active local recording with the same ISRC that passes the duration and version checks. Other associations SHALL require explicit selection. Syncbox SHALL recheck ISRC matches before writing and reject the entire reviewed event plan if a match is no longer valid.

#### Scenario: Remix resembles a local original
- **WHEN** a linked remix resembles a local original by title, artist, or duration and the two carry different ISRCs
- **THEN** the original is not automatically selected and the remix retains its exact-source acquisition target

#### Scenario: Linked item already in the collection under another acquisition
- **WHEN** a linked Deezer item carries an ISRC, no recorded provenance resolves it, and an active local collection content carries the same ISRC within the duration guard
- **THEN** the track is matched to that content with full confidence and no acquisition is offered

#### Scenario: Linked item without ISRC
- **WHEN** a linked item carries no ISRC and no recorded provenance resolves it
- **THEN** the track remains unresolved and no fuzzy or staged-file association is made

#### Scenario: ISRC association no longer valid at apply time
- **WHEN** an ISRC-matched exact-source row is applied and the matched content is no longer active or no longer carries that ISRC
- **THEN** Syncbox returns `stale_snapshot` without writing any track to Rekordbox
- **AND** sending the remaining tracks requires a new review and confirmation

#### Scenario: Exact Deezer item is unavailable
- **WHEN** a linked Deezer item is unavailable but another item has the same ISRC
- **THEN** acquisition fails for the linked item without automatically downloading the other item
- **AND** retries and manual acquisition requests cannot silently substitute another provider or item

#### Scenario: Subsequent rematch or staged-file scan
- **WHEN** a linked SoundCloud item is still missing and a later matching or staging scan finds an approximate candidate
- **THEN** the scan does not silently associate that file with the linked item
