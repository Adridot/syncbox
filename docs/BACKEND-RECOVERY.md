# Recovering an interrupted operation

Close Rekordbox and its background agent. Pause changes to the collection and
keep the Syncbox data directory, backup folder and music files together. Use a
separate copy for investigation. Database recovery cannot reconstruct audio.

| What happened | What to expect | Next step |
| --- | --- | --- |
| A backup or preflight check failed | Syncbox stops before the collection write. A completed backup may exist even when the write failed. | Check free space, access and the mounted volume. Refresh the preview. |
| A drive disappeared or a selected file changed | Without the drive, an event apply is refused and no row changes. If a reviewed file is gone, its row returns to missing and the whole event plan is refused. A library apply is refused in the same way without the drive; if only one file or link is gone, that track returns to the ones to find and the others are written. A change detected during the write aborts the transaction. | Reconnect the drive. Verify the edition before selecting a replacement. |
| Sync finished partially | Each successful playlist has its own committed data and history. Failed or skipped playlists have no new successful run. | Review the per-source result. Wait for any provider cooldown before retrying. |
| The app stopped during a merge, library import, event apply or removal of tracks from an event | The two databases commit separately. Syncbox checks the saved operation before publishing its local links. | Reconnect the original drive, close Rekordbox and its agent, then choose **Check now** in the diagnosis, from the banner or from Settings > General. Check the result before repeating the action. |
| The app stopped while deleting an event | The event keeps the reviewed plan. If Rekordbox was updated, only the folder is left to empty: files added, changed or used elsewhere since stay there and are named. If not, the deletion is planned again, never replayed. | Open the event and choose **Finish deleting…**. Syncbox checks the collection first and never writes twice. |
| A restore stopped partway through | A recovery journal and the staged files describe the pending replacement. Startup first tries to complete it or return to its saved snapshot. | Keep these files intact. What Rekordbox wrote since the cut is saved first, as a backup named *Before finishing an interrupted return*. Close Rekordbox and restart one instance of Syncbox. If recovery is refused, preserve the entire directory for diagnosis. |
| The answer to a restore was lost | Both databases are replaced together, or neither is. | While the dialog is open, choose **Check now**: it compares Rekordbox with the backup and says whether it went back. After a restart, open **Settings → Backups** and choose **Go back…** on the same backup: the review says if Rekordbox is in that state already. If it was before the restore too, or if Rekordbox was used since, nothing can tell: look at your events. |
| Migration failed | Syncbox retains a consistent pre-upgrade copy under the old schema version. Repeated upgrades preserve prior copies with distinct suffixes. | Preserve the current database, any sidecars and all versioned copies together. Rehearse recovery on an isolated copy before replacing data. |

Data and settings exports are prepared in a temporary file before publication.
A failed preparation leaves the previous export in place. Check the destination
after a system interruption and avoid saving exports inside a recovery folder.

The backup list reads metadata to avoid hashing the entire history. **Go back…**
reads the chosen copy in full first (`GET /api/doctor/backups/{name}/check`) and
shows what would change. A verified manifest covers its listed files at
verification time, so the restore verifies them again. A legacy backup without a
manifest, or with Rekordbox data alone, is listed but not offered: the interface
cannot prove its contents. Without the music folder, the list is refused rather
than empty.

## Interrupted links

Schema 16 adds one pending operation to the Syncbox database. The paired
backup precedes the journal. Startup checks the journal before starting
background jobs. A new write also retries verification. The local API
reports `link_recovery_pending` on `GET /api/status` while a check is pending.
Use `POST /api/doctor/links/recover` to retry without starting another action.

`link_recovery` on the same route describes the operation: its kind, time,
event and tracks. Its `state` is `pending` (not checked yet), `blocked`,
`repaired`, `uncommitted` or `accepted`. The last three stay until the engine
stops or a later send or merge succeeds, so that the interface can tell how it
ended. When blocked, `reason` says why:

| Reason | Way out |
| --- | --- |
| `rekordbox_open` | Quit Rekordbox and its agent, then check again. |
| `database_unavailable`, `audio_unavailable` | Reconnect the drive, then check again. |
| `database_replaced`, `collection_changed`, `links_changed`, `audio_changed` | Something changed since. No later check can prove the outcome. Settle it track by track, or decide on a paired restore. |
| `unreadable` | The journal or a database could not be read. The log says where the check stopped. |

| Result | Meaning |
| --- | --- |
| `clean` | No pending operation remains. |
| `repaired` | The collection matches the intended result. Syncbox applies the local references and their statuses and clears the journal in one transaction. |
| `uncommitted` | The collection still matches its original state and differs from the intended result. Syncbox clears the journal and leaves the links unchanged. |
| `blocked` | Verification failed. The journal remains in place. Conflicting writes return HTTP 409 with `link_recovery_required`. The message `link_write_interrupted` marks the write that was itself cut: Rekordbox may have received it. |

Verification uses a read-only collection transaction. It checks the original
database, local rows, recording and membership identities, playlist positions,
cues and update counters. A repaired link also requires the same readable
audio file. A drive that was unplugged and plugged back in is recognized, even
if the system gives it another device number. A replaced drive, another edit
in Rekordbox or a changed local choice can prevent repair. Recovery never replays
the operation, changes a playlist XML file, moves audio or automatically restores
a backup. After a removal, the files that were to be trashed stay in the folder
of the event, among its files outside the list.

Exporting a set from the history changes no link of Syncbox, so it has no journal
either. The name in a reviewed plan is free in the `Historiques` folder: once the
engine is back, a playlist of that name there means that the export was written.
The next name proves nothing, it also follows the name and the date of the set. An
error after the commit, such as a playlist XML that cannot be saved, is settled in
the same way and leaves the line `History export written, then failed` in the log.
Every export starts with a line `Writing history export` that has the number of
the set and its counts. No request line after it means that it was cut.

Removing tracks that were never applied writes nothing to Rekordbox, so it has no
journal. Their files go to the trash first. After a cut, the tracks are still in
the list: remove them again.

### Settling it by hand

When no proof is possible, or when an audio file is gone for good, the
diagnosis offers **Look at them one by one**. `GET /api/doctor/links/review`
lists each track with what Rekordbox holds now. It works with Rekordbox open,
and without the music folder: only the Rekordbox database has to be there.
A lost or moved music folder can then be corrected in Settings once the operation is
settled. A Rekordbox database that is no longer at its place can be chosen again
in **Settings → Folders** right away, and again after a wrong choice, until it
is the file the write went to. Moved on the same disk, it is still recognized;
a copy is not, and is settled by hand.

The user answers for every track, then accepts with
`POST /api/doctor/links/accept`:

- A recognized track is linked in Syncbox, as a finished send would have done.
  Only a track present in Rekordbox with its tag can be linked. For an event,
  its playlist must be there too: otherwise its tracks stay to send, and the
  next send puts the playlist back.
- Any other track keeps its state and can be sent again. A file already
  imported is not imported twice.
- For a merge, the question is whether each copy was replaced.
- For a removal, the question is whether each track left the event. One that is
  not confirmed stays in the event as it was: remove it again if needed.

Accepting requires Rekordbox closed. It is refused if anything changed since
the list was read. If a proof is possible after all, it is used instead of the
answers. Only the Syncbox database is written. A journal that cannot be read
has no track to list: the paired restore is then the only way out.

While blocked, diagnostic reads and exports remain available. Background jobs
pause. Performance history shows the last local data. An unfinished download
may restart. If reconnecting the original files and closing Rekordbox do not
resolve the issue, preserve the current files and compare the latest verified
pre-operation pair before explicitly restoring it. A paired restore replaces
both databases and can undo later edits. Leave the journal intact.

## Release checks

Run the offline sidecar suite, UI tests, type check and locked shell build
check. Use the [private fixture guide](../sidecar/tests/testdata/README.md)
for full lifecycle tests. Check migration from schema 12 and from every schema
since 14 to the latest one, and a second upgrade after restoring and editing the old copy. Compare ordered
playlist positions, cues, tags, selected recordings and retained audio after
both success and interruption. Keep private fixtures outside public CI.

For a support report, include the app version, operation, status, duration,
counts and any error code. Review log excerpts before sharing them. Exclude
database files, audio, account details, paths and provider credentials.
