# User Guide

Syncbox supports macOS 14 or later on Apple Silicon. It is an ad-hoc
signed application with no Developer ID signature, notarization, or automatic
updater. Public availability and successful download-back evidence are recorded in the
release closure report (archived in git history).

## Install and first launch

1. Download the disk image from the
   [latest release](https://github.com/Adridot/syncbox/releases/latest), open it,
   and drag `Syncbox.app` to Applications.
2. Launch the app once. If macOS blocks an artifact you trust, open **System
   Settings → Privacy & Security**, select **Open Anyway**, then confirm
   **Open**. See Apple's current
   [unknown-developer guidance](https://support.apple.com/guide/mac-help/mh40616/mac).

3. On the first page, select the Rekordbox `master.db` file and a storage root.
   The usual Rekordbox path is
   `~/Library/Pioneer/rekordbox/master.db`. Syncbox validates both paths before
   showing them as ready.
4. Spotify is optional. To enable playlist features, create a Spotify
   developer application, enter its public Client ID in Settings, and register
   this exact redirect URI:

   ```text
   http://127.0.0.1:8765/callback
   ```

   Choose **Connect Spotify**. Authorization opens in the system browser and
   returns to the local Syncbox callback. Syncbox uses read-only playlist
   scopes and PKCE; it does not ask for a Spotify password or client secret.

Application state is stored under
`~/Library/Application Support/Syncbox`. OAuth tokens live in a separate
encrypted SQLCipher secret store protected by an owner-only per-install key.
Syncbox does not use Keychain in this ad-hoc-signed, non-Developer-ID release.
The durable macOS bundle identifier is `io.github.adridot.syncbox`; changing
to that identifier does not move this product-named data directory, so existing
settings and encrypted secrets remain available after an update.

An update may add columns to that database, and an older version then refuses to
open it. Syncbox first keeps a copy of it as it was, `syncbox.db.v12` for
example. To go back to the older version, quit Syncbox and put that copy in the
place of `syncbox.db`. What you did in Syncbox since the update is not in that copy.

## Rekordbox write safety

Reading and previewing are separate from mutation. Before a Rekordbox database
write, Syncbox requires Rekordbox and `rekordboxAgent` to be closed, creates a
timestamped backup, revalidates the exact preview, and rejects stale database
state. Database deletions are soft deletes. Owned audio deletion uses the
macOS Trash first and requires explicit consent if an irreversible fallback is
the only available option.

Audio ownership is explicit:

- `app_managed`: audio under `<storage root>/_syncbox/events/` or
  `<storage root>/_syncbox/inbox/`;
- `permanent_library`: files under `<storage root>/rekordbox/`;
- `external`: every other location.

Syncbox does not treat all files under one generic "protected" flag, and it
does not move or rename ordinary library audio as a background action.

## Main screens

The title bar holds the four places and the settings (⌘1 to ⌘4, and ⌘,). It
also says what Syncbox is doing, and when it waits for you to quit Rekordbox.
Everything can be prepared while Rekordbox is open; only writing needs it closed.

### Events

Use **+** beside **My events** to enter a name, an optional date and an
optional Spotify playlist. After the first apply, the name stays locked to
the Rekordbox tag and smart playlist. Use the event menu to change the date
or pin the event above the others.

Syncbox reopens the last event and track on this Mac. Searches and filters
last until you quit. Use **⌘F** to search for a title, artist or set number
such as **#38**. Tab moves to the list. Use the arrow keys to move, Return
to open a track and Escape to close the panel. The lists on the left of Events,
History and Library work the same way: Tab reaches the open item, the arrow keys,
Home and End move, and Return opens. In a narrow window the arrow
beside the event name opens the event list.

Paste one or several links to tracks, albums or playlists in the link field.
Single tracks enter the event at once, in the order of their links. An album or
a playlist first shows its tracks: choose them, then press **Add … tracks**. A
link Syncbox cannot use stays under the field, even after you leave the event:
correct it and try again. What you confirm or correct later goes to the end.

**Downloads**, beside the event name, shows what waits, runs, worked or failed
for this event, then the downloads of your other lists. Trying again takes the
failed tracks only. Opening or closing the panel starts nothing. You can compare
versions meanwhile: a version you ticked is still ticked when you come back.

The panel of a track tells its source, its file, its audio analysis and its tag
in Rekordbox apart. **Unknown** or **Not checked** means Syncbox could not
verify it. If a file in the event folder is not used by any track, the event
says so: open that notice to see the names and the folder, or to move them to
the trash. Otherwise the files stay there until you delete the event.

Open a missing
track to buy it on Beatport or Bandcamp, use a file you have or download it
with the optional add-on. Check the version before buying. **Add files from
a folder…** opens the event folder. Syncbox checks it when you return.

Compare the requested length with the available recordings. Picking a version
affects only this track in this event. **Mark as missing** lets you look for
another file; **Pick another version…** undoes it. Other requests shown in the panel are read-only.

Review the listed tracks, versions and My Tag before you apply. A search or
filter can hide tracks included in the batch. The window also names what stays
out, and why. If anything changes before you confirm, nothing is written:
Syncbox shows the difference and asks you to review the new plan. Applying
creates or updates the tag and smart playlist. Applying again only writes what
changed.

**Read the Spotify playlist again** lists what was added, renamed, returned or
left since the last reading. Nothing is written to Rekordbox. A track that left
stays until you keep or remove it. What you added yourself does not move, and
what you refused or removed does not come back. The list of changes stays until
the next reading or until you quit.

**Select tracks to remove…** lets you tick tracks, then says what happens to
each one. A track you already had only loses the tag of the event. One added for
this event and used nowhere else leaves Rekordbox, and its file goes to the
trash. A track never applied leaves the list, and the file downloaded for it goes
to the trash. If a track added for this event also has other tags, sits in one of
your Rekordbox playlists, or serves another event or a followed playlist, the
removal waits: the window says what to do.

Deleting one or several events always shows what goes first, with the other
files of the folder. A track added by Syncbox that carries other tags, sits in
one of your playlists, or serves another event, is kept: its file moves to
`<storage root>/rekordbox/Collection/`, with its cue points and its playlists.
Files you already had do not move. If another event is about to send a file
stored in this folder, the deletion waits: send it or remove it there first.

If a deletion is cut, the event says **Deletion to finish**. When Rekordbox was
already updated, only its folder is left to empty. A file added or changed since,
or used elsewhere by now, stays there: the window names it before you confirm,
since Syncbox will not show that folder any more. When Rekordbox had received
nothing, the window shows what the deletion would do now.

If a removal is cut, Syncbox checks how it ended when it starts again. It never
writes twice, and a file left behind shows among the files outside the list.

### History

Your sets, rebuilt from the Rekordbox history: the one in progress, your
favorites, then the others by date. The list shows sets of 10 tracks or more,
and shorter ones when you named or starred them. Ask for 25 tracks or for all
sets above it; the bottom of the list says how many are left out. The star keeps
a set on top. **Hide this set** takes it out of the list until you ask for all
sets, where the same menu brings it back. A set copied from a USB stick lost its
date: type it.

**Review export** shows the playlist before it is written: its folder, its name,
how many tracks, the repeats, and what stays out because it left your collection.
The list beside it marks those tracks. The set in progress waits until you quit
Rekordbox: it could still change. A track played twice is in the playlist
twice. A track without a file goes in as a Spotify stream when Syncbox knows
which one it was. If the set or the collection changes before you confirm,
nothing is written and Syncbox shows what changed. If the engine stops during the
export, **Review export** on that set says whether the playlist was created, before
it offers another one. Once Syncbox has been closed, look in the Rekordbox folder
**Historiques** instead.

### Library

Follow the Spotify playlists you sort your music with, and choose the Rekordbox
tag their tracks get. Syncbox reads them again once a day, or when you ask. The
list on the left shows the playlists with something to do, and **Show all** the
others. **Set aside** hides a track you do not want. Stopping to follow a
playlist changes nothing in Rekordbox.

The tracks that need most care come first. When at least three tracks wait for a
tag that is not the name of their playlist, and most of them already share
another one, Syncbox holds them back and asks: use the tag they share, or keep
the one you chose. It asks once on this Mac, and holds them until you answer.
This is a rule on names and counts: it can miss a mistake, so read the review.

**Review additions** shows each track and its tag before anything is written. To
send only some of them, tick them: ticks stay when you filter or search, until
you open another playlist. If a track or a tag changes before you confirm,
nothing is written and Syncbox shows what changed. Afterwards, the same panel
says which tracks were applied. One whose file is gone is left out, and is to be
found again.

If the engine stops while writing, Syncbox says what was written once it can read
your collection again, and nothing before that.

If Spotify refuses a playlist, a message names it and its button reads that one
only. The others keep what they received.

When tags cannot be verified, check the collection and reconnect the drive
before applying changes. Downloaded files whose tag may be wrong wait as well. A disconnected drive can make a track appear missing.
If you chose a file and its contents have changed, select it again to confirm
the new recording.

### Collection

The collection checks cover duplicates, missing files, tracks without a tag
and titles to clean up. Merges, tags and title fixes are reviewed in a side
panel before anything is written. If the collection changes before you confirm,
nothing is written and Syncbox shows what changed. Any change in Rekordbox
counts, even to another track: if nothing is listed, your plan is the same, so
review it again and confirm.

Duplicates come one group at a time, starting with the first that can be merged,
with their copies side by side. Syncbox suggests an available copy, prioritizing
cue points, then bitrate and plays. **Review the merge** lists the cue points,
the tags and the playlist positions of the copy you keep, and says when the file
of a replaced copy is out of reach.

A merge moves tags and playlist references to the chosen entry, preserving
every position and repetition. It deactivates the other database entries and
keeps **every audio file in place**, including files outside your library.
The merge does not reclaim disk space. If several copies have cue points,
the chosen file is unavailable, or the metadata conflicts, the merge stops.
The play count of the replaced copies is not carried over.

A file on a drive that is not plugged in is not lost: Syncbox names the drive,
and does not let you remove its tracks or download them again. A file that cannot
be read is treated the same way. Plug the drive in, then choose **Check now** in
Missing files or Duplicates. If it was renamed or is gone for good, choose **Use a
file I have…** in the **…** menu of each track in Missing files.

A merge still works when only a replaced copy is on such a drive. While your
music folder itself is not there, nothing is written: plug its disk back in, or
choose its new place in the settings.

### Settings

- **Music services**: the Spotify connection, and the optional download add-ons.
- **Folders**: the Rekordbox database and your music folder, as on the first page.
  Changing the music folder moves nothing: the backups and downloads made so far
  stay in the previous one, which is named.
- **Backups**: go back to an earlier state, and choose how many recent backups
  to keep (20 by default, 0 keeps everything). After a successful write,
  Syncbox also keeps one copy from each of the latest 48 hours, 30 days,
  12 weeks and 12 months with backups. These are periods with activity.
  An older copy can survive a long gap between sessions.
- **General**: language, moving to another computer, and the log.

Each backup says what is known of its contents:

- **Not verified**: its files are there, and Syncbox has not read them in full.
- **Verified**: read in full since Syncbox started, and identical to what was saved.
- **Damaged**: a file is missing or changed. It cannot be used.
- **Too recent**: it comes from a newer Syncbox. Update to use it.
- **No proof**: a copy from an old version, without a list of its files or
  without the Syncbox database. Syncbox does not go back to it.

**Go back…** reads the whole copy first, then compares the tracks, playlists,
events and performances of now with those of then. Nothing is replaced before you
confirm. Rekordbox and Syncbox go back together: everything changed since is
undone in both, except the two folders chosen on this Mac. The present state is saved first, so you can come back to it.
Audio files do not move, and deleted ones do not come back. Close Rekordbox and
its agent, plug in the disk of your music folder and let active downloads finish.
If the engine stops meanwhile, **Check now** says whether Syncbox went back.

If Syncbox stopped during a merge, library import or event apply, quit
Rekordbox and its agent, reconnect the original drive, then open **Diagnosis** from the banner or from Settings >
General and choose **Check now**. Syncbox can repair its links when Rekordbox
confirms the outcome. It never sends the operation again. An uncertain result
pauses writes and downloads and leaves your collection, playlist files and
audio in place. If Rekordbox changed in the meantime, choose **Look at them one
by one**: say for each track whether it is the right one, then accept. The
others stay to send. This also works when the music folder is lost or moved.
If recovery stops, keep the backup folder and the Syncbox data directory intact.
See [Recovering an interrupted operation](BACKEND-RECOVERY.md).

The settings file contains no secret. The complete export is one coherent copy
of the Syncbox database. Neither contains the Spotify or Deezer session.
Before a complete export is imported, Syncbox compares its events, playlists and
performances with yours, and asks. The data it replaces is kept in a file that
the message lets you open in the Finder. A file from a newer Syncbox, or that is
not a Syncbox export, is refused and changes nothing.

### Optional downloads

Buying stays the recommended way. The Deezer add-on is off by default: turn it on
in **Settings → Music services**, install it, and save the session of a Premium
account. Syncbox checks the size and the SHA-256 of the add-on before using it.
YouTube and SoundCloud links use a separate add-on. Only download music when
your account and local law allow it.

## Managed storage

With `<storage root>` configured, Syncbox derives:

```text
<storage root>/
  rekordbox/                 permanent-library ownership
    Collection/              retained event tracks migrated here
  _syncbox/
    inbox/                   app-managed incoming work
    events/                  app-managed event staging
    acquisition/             retained per-job acquisition outputs
    backups/                 Rekordbox database backups
```

Back up your music library independently. Syncbox database backups protect
Rekordbox metadata; they are not copies of your audio files.

## Current release limits

- Apple Silicon and macOS 14+ only;
- no Developer ID, notarization, Keychain, Windows build, or auto-update;
- the base app contains no download component and works without them;
- optional Deezer acquisition requires the matching GitHub Release asset,
  explicit enablement, a Premium credential, and an ISRC;
- YouTube and SoundCloud links need their own add-on, and there is no search
  in either service;
- the private automated Rekordbox fixtures and the owner-approved Rekordbox
  7.2.16 disposable-copy walkthrough pass with CommonCrypto; the untouched
  live data directory was restored exactly after the checks.
