## Why

The library sent every pending tag in one press. A playlist set to a wrong tag, seen on a real collection (41 tracks), would have written it everywhere. One playlist Spotify refused hid behind a general message, and all of them had to be read again.

## What Changes

- Tell the clear additions apart from the tags that look wrong. The second ones are never sent before the user settles them.
- Review the tracks and their tags in a side panel. Write that plan or nothing, then say what became of each track.
- Name the playlists that could not be read, and read them alone.
- Show the playlists with something to do. The others are one press away.
- **BREAKING** `POST /api/library/apply` takes the reviewed tracks instead of their numbers.

## Capabilities

### New Capabilities

- `library-review` covers the levels of care, the review and the targeted reading.

### Modified Capabilities

- `staged-file-integrity`: a library import without its drive changes no track.

## Impact

No migration. The library list gains `current_tags`. The review of an event and that of the library share their code.
