# Rekordbox verification, 2026-12-26

The [v0.11 review contract](SPEC-UNIFIED.md#9-implemented-design-decisions) governs these checks. Syncbox performed its writes on disposable data. Database readback proves what Syncbox stored. All five native Rekordbox checks remain open for 0.12.0.

## Syncbox 0.12.0 on macOS

The production UI and engine ran against private copies of a collection and its media. The following observations combine Syncbox screen checks with separate database and file comparisons.

- **History.** The export panel showed three plays in order and one retained repeat. The first and third rows played the same local track. Reopening the exported copy proposed a new playlist name to avoid a collision.
- **Restore.** The review showed two changed tracks and one fewer playlist. The restored copy showed the original name available again and the favorite cleared. Undo restored the playlist and the favorite.
- **Library.** After confirming the suggested tag, the review listed the two selected tracks and counted one excluded track. Only the selected tracks received the tag. All three kept their previous tags.
- **Merge.** The review kept the copy with a cue at playlist position 1 and showed positions 3 and 5 transferring to it. Readback confirmed all three positions, the original cues and both audio files.
- **Removal.** The review separated an owned track from an event-only track. The event showed its single remaining track afterwards. Only the event tag was removed from the owned track. The exclusive test file was verified in Trash on a disposable APFS volume.

Chromium and WebKit both played the local copies from the event and library views. Switching tracks stopped the previous player. The Spotify links remained available. No provider playback was needed.

### Native validation is pending

Rekordbox 7.3 did not stay open with the redirected profile, including with an unmodified control copy. Its separately launched agent could still access the default collection. An integrity comparison found changes confined to the agent registry. The original database files were restored and verified against their pre-test hashes. Do not rely on redirecting the home directory to isolate the agent. Use a separate macOS account with cloud sync disabled and independent test media for the remaining checks.

## Evidence and remaining checks

Use an isolated Rekordbox profile and a backed-up test collection with its own media. Quit Rekordbox and its agent before each Syncbox write. Review the exact tracks and paths first. Reopen Rekordbox for each readback. Record the build and observations without publishing private media, paths or identities.

| OpenSpec task | Evidence from this run | Remaining Rekordbox check |
| --- | --- | --- |
| [History 3.2](../openspec/changes/review-history-export/tasks.md) | [Encrypted export](../sidecar/tests/test_history_export.py) kept three plays in order, including the first track at positions 1 and 3. | Check both positions in the exported playlist under **Historiques**, then quit and reopen Rekordbox to check persistence. |
| [Restore 3.3](../openspec/changes/review-settings-restore/tasks.md) | The same test counted two changed tracks and one playlist. A paired restore removed the playlist and reverted a Syncbox favorite. Restoring the safety snapshot brought both back. | Compare the reviewed counts and playlist contents in the restored collection. Verify markers, cues and tags on the affected tracks. Audio files are outside the database restore. |
| [Library 3.2](../openspec/changes/review-library-apply/tasks.md) | [Library review](../sidecar/tests/test_library_review.py) added only the reviewed missing tags and preserved prior tags. | Check the selected tracks, one unselected control and their existing My Tags. |
| [Merge 3.2](../openspec/changes/review-collection-fixes/tasks.md) | [Collection review](../sidecar/tests/test_collection_review.py) transferred both playlist positions, preserved cues and files, and refused two cued copies. | Compare each position and cue against the preview, including repeated positions. Verify playback and both files. |
| [Removal 6.2](../openspec/changes/add-event-track-removal/tasks.md) | [Mixed removal](../sidecar/tests/test_remove_review.py) kept the owned track and trashed only the event-exclusive file using a test trash destination. | On an event copy, verify only the event tag disappeared from the owned track, the exclusive entry is gone, its file is in Trash, and the smart playlist still contains the other tracks. |

## Storage interruption

On macOS 27.2.1 (26B131), a disposable APFS disk image hosted a synthetic SQLCipher collection in WAL mode and its audio. The [interruption harness](../sidecar/tests/test_interrupted_apply.py) stopped a child before and after commit for both library and event writes. The pending Syncbox database was kept on the host for recovery.

- While the volume was ejected, all four checks returned `blocked` with `database_unavailable`, retained the journal and identified the audio volume as `drive_unplugged` by name.
- After remounting, both pre-commit cases returned `uncommitted` and both post-commit cases returned `repaired`. A second check returned `clean` in every case. The collection, WAL and audio bytes were unchanged by recovery.
- [Recovery 3.5](../openspec/changes/recover-interrupted-links/tasks.md) and [Collection 3.3](../openspec/changes/review-collection-fixes/tasks.md) still require a physical external drive. For the physical rehearsal, stop the test process first and eject safely. Never unplug during a write.

## Earlier tasks

- [Playlist refresh 7.2](../openspec/changes/add-event-playlist-refresh/tasks.md) remains owner-deferred. The current [event view](../ui/src/components/EventDetail.vue) lists additions, renames, returns, departures and refusals. The event list counts pending work by status. The former `+n` badge is obsolete. A controlled playlist can exercise the changes while checking that Rekordbox stays untouched. No live playlist was refreshed.
- [Deezer 5.2](../openspec/changes/reconcile-deezer-event-tracks-by-isrc/verification.md) concerned a removed migration. The old preview does not authorize a repair. [Current matching](../openspec/specs/event-source-acquisition/spec.md) still checks recording identity and refuses a stale event plan as a whole.
- [Native window checks 5.2–5.4](QA_MACOS_WINDOW_CHROME.md) have a separate evidence matrix.
