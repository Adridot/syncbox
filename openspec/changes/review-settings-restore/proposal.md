## Why

Going back to a backup replaced both databases in one press, on a list that had only looked at file sizes. A damaged copy was offered like a good one, nothing said what would be undone, and a lost answer looked like a failure. An import of all the data said nothing of what it replaced. With the music folder unplugged, the list said that there was no backup.

## What Changes

- Say what is known of each backup: not verified, verified, damaged, too recent, no proof.
- Read a backup in full before going back to it, compare now with then, and only then ask.
- Settle a lost answer by comparing Rekordbox with the backup.
- Compare the data of an import before it replaces the present one, and show where the replaced data is kept.
- Reach the lists of Events, History and Library in one press of Tab, and move with the arrows.
- **BREAKING** `GET /api/doctor/backups` and the restore are refused while the music folder is not there. Several errors have a code instead of an English sentence.

## Capabilities

### New Capabilities

- `settings-restore` covers the proof of a backup, the review of a restore and of an import, and the folders.

## Impact

No migration. New routes: `GET /api/doctor/backups/{name}/check` and `POST /api/data/inspect`.
