# Recovering an interrupted operation

Close Rekordbox and its background agent. Pause changes to the collection and
keep the Syncbox data directory, backup folder and music files together. Use a
separate copy for investigation. Database recovery cannot reconstruct audio.

| What happened | What to expect | Next step |
| --- | --- | --- |
| A backup or preflight check failed | Syncbox stops before the collection write. A completed backup may exist even when the write failed. | Check free space, access and the mounted volume. Refresh the preview. |
| A drive disappeared or a selected file changed | Before writing, invalid rows return to missing. A change detected during the write aborts the transaction. | Reconnect the drive. Verify the edition before selecting a replacement. |
| Sync finished partially | Each successful playlist has its own committed data and history. Failed or skipped playlists have no new successful run. | Review the per-source result. Wait for any provider cooldown before retrying. |
| The app stopped after a collection commit | The two databases commit separately. The collection can contain an entry or a merged group before Syncbox records the final links. Audio remains in place after a merge. | Check the collection, playlist order and application links before repeating an action. If they disagree, restore the matching pre-operation pair from Settings. |
| A restore stopped partway through | A recovery journal and the staged files describe the pending replacement. Startup first tries to complete it or return to its saved snapshot. | Keep these files intact. Close Rekordbox and restart one instance of Syncbox. If recovery is refused, preserve the entire directory for diagnosis. |
| Migration failed | Syncbox retains a consistent pre-upgrade copy under the old schema version. Repeated upgrades preserve prior copies with distinct suffixes. | Preserve the current database, any sidecars and all versioned copies together. Rehearse recovery on an isolated copy before replacing data. |

Data and settings exports are prepared in a temporary file before publication.
A failed preparation leaves the previous export in place. Check the destination
after a system interruption and avoid saving exports inside a recovery folder.

The backup list reads metadata to avoid hashing the entire history. A verified
manifest covers its listed files at verification time. An unchecked listing
still needs verification. A legacy backup may contain only Rekordbox data.
Confirm which files are present before choosing a restore point.

## Release checks

Run the offline sidecar suite, UI tests, type check and locked shell build
check. Use the [private fixture guide](../sidecar/tests/testdata/README.md)
for full lifecycle tests. Check migration from schema 12 and 14 to 15 and
a second upgrade after restoring and editing the old copy. Compare ordered
playlist positions, cues, tags, selected recordings and retained audio after
both success and interruption. Keep private fixtures outside public CI.

For a support report, include the app version, operation, status, duration,
counts and any error code. Review log excerpts before sharing them. Exclude
database files, audio, account details, paths and provider credentials.
