<p align="center"><img alt="" src="shell/src-tauri/icons/128x128@2x.png" width="96" height="96"></p>
<h1 align="center">Syncbox</h1>

<p align="center">
  <b>Find music in Spotify. Play it in Rekordbox.</b><br>
  A macOS app that bridges the two — and keeps your DJ collection clean along the way.
</p>

<p align="center">
  <a href="https://github.com/Adridot/syncbox/actions/workflows/ci.yml"><img alt="CI" src="https://img.shields.io/github/actions/workflow/status/Adridot/syncbox/ci.yml?branch=master&label=CI"></a>
  <a href="https://github.com/Adridot/syncbox/releases/latest"><img alt="Latest release" src="https://img.shields.io/github/v/release/Adridot/syncbox"></a>
  <a href="LICENSE"><img alt="License" src="https://img.shields.io/github/license/Adridot/syncbox"></a>
  <img alt="Platform" src="https://img.shields.io/badge/macOS-14%2B%20Apple%20Silicon-000000?logo=apple&logoColor=white">
</p>

[![57 tracks for the night, 3 still need you: watch the 22-second video](docs/assets/syncbox-launch.jpg)](docs/assets/syncbox-launch.mp4?raw=true)

[Watch the 22-second video](docs/assets/syncbox-launch.mp4?raw=true) · 1080p · Music, no narration.
The real 0.11.0 interface, with made-up music. [Video credits](docs/assets/launch-video-credits.md).

## What is Syncbox?

Spotify is where most DJs find music. [Rekordbox](https://rekordbox.com) is
where they play it. Nothing connects the two, so the crate you built all week
has to be rebuilt by hand before every gig.

Syncbox does that work for you. It reads the Spotify playlists you choose,
finds which of those tracks you already own, and writes the result back into
Rekordbox as tags and playlists. Along the way it cleans up what a collection
accumulates over the years — duplicates, broken file links, untagged tracks,
messy titles.

It runs entirely on your Mac. There is no account to create and no server to
sign in to.

Four places, in one window: **Events** for the gigs you prepare,
**History** for the ones you played, **Library** for the playlists you
follow, **Collection** for what needs fixing. Each one opens on what is left to
do.

## Who it's for

- You crate-dig in Spotify but perform from Rekordbox, and you retype the
  bridge between them before every set.
- Your collection has grown past the point where hand-tagging is realistic.
- You prepare gig-specific sets and want to know, in one place, which tracks
  you still need to buy.
- You want to know what you actually played six months ago.
- You do not want a tool improvising inside your Rekordbox database.

## Before you download

Honest limits, up front:

- **macOS 14 or later, Apple Silicon only.** No Intel build. No Windows build.
- **The app is ad-hoc signed** — it has no Apple Developer ID signature and is
  not notarized, so macOS will warn you the first time you open it. The
  [Install](#install) section shows what to do.
- **No auto-update.** New versions are downloaded manually.
- **Your data stays on your Mac.** No Syncbox account, no Syncbox server. The
  only network traffic is what you ask for: Spotify once you connect it, the
  links you paste, covers from the image servers of Spotify and Deezer, the
  store searches you open in your browser and, if you ever enable them, the
  optional add-ons and their lookups. What is requested and where it is stored is
  itemised in [docs/PRIVACY.md](docs/PRIVACY.md).
- **Free**, MIT-licensed, and built by one person.

## Features

### Find in Spotify, play in Rekordbox

*The problem:* you follow a playlist all month, then discover on Friday that
none of it is tagged in Rekordbox.

Follow a Spotify playlist and Syncbox matches every track against the music you
already own — first by the recording's unique industry identifier (which both
services carry), then by title and artist when that identifier is missing. Each
playlist says what is left to do: tracks to find, versions to pick, tags to
write. Syncbox shows each track with its tag, holds back a tag that looks wrong,
and writes once you confirm. The tags are **MyTags**, Rekordbox's own tagging
system. When several recordings could be the right one, Syncbox asks;
nothing is applied silently.

![Library screen: the followed Spotify playlists on the left, each with what is left to do, and on the right the tracks with their tag: those whose tag looks wrong are held back, the others are ready to review](docs/assets/library.png)

### Events — one gig, one set

*The problem:* a gig has a name, a date and a tracklist. Rekordbox has a flat
pile of playlists.

Create an event from the playlist your client sent, or empty. Syncbox turns it
into a MyTag and a smart playlist inside Rekordbox. The top of the event says
how far the set is and what is left, and one button leads to the next thing to
do. When several recordings could be the one you asked for, they are listed with
their length and quality. Each missing track carries its own actions: Beatport
and Bandcamp searches, so you can buy from the store or the artist — purchase
links remain the primary path — or a file you already have. Events stay open after you apply them: add tracks
later, apply again, and only what changed is written. A recording you already
own is never imported twice.

An optional Deezer component exists for tracks you cannot buy anywhere. It is
distributed separately, disabled by default, requires explicit setup, and is
never needed for anything else in the app.

You can also paste links, several at once: Spotify and Deezer tracks, albums and
playlists, YouTube and YouTube Music, SoundCloud tracks and sets. A single track
goes straight into the event; for an album or a playlist, you choose what to
take. A Deezer, YouTube or SoundCloud link means that exact recording: a track
of your collection is used instead only when it carries the same identifier,
never because its title or artist looks alike, so a remix is not taken for its
original. YouTube and SoundCloud use a separate, opt-in add-on, distributed
alongside the application with pinned dependency notices. See
[component setup and limits](web-audio-component/README.md).

![Events screen: the dated events on the left, a set of 41 tracks in the middle with 40 of them applied, and on the right the recordings of the last one, side by side with their length and quality, to pick the right version](docs/assets/events.png)

### A clean collection

*The problem:* after a few years, every collection carries duplicates, dead
file links, tracks that escaped your tagging habit, and titles still wearing
junk from wherever they came from.

- **Duplicates** — compare the copies side by side, one group at a time, and
  read what the merge does before it is written. Syncbox checks that the chosen
  copy is available and protects cue points. It transfers tags and every
  playlist position, including repeated entries, and keeps all audio files.
  Groups with conflicting evidence stay available for review.
- **Missing files** — finds tracks whose audio file is gone. Replace it with a
  file you own, or remove the track with a reversible soft delete. Files on an
  unplugged drive, or that cannot be read, are not counted as missing, and
  cannot be removed.
- **No tag** — shows the tracks no tag-based playlist will ever bring up, and
  lets you tag them all in one go, after a last look.
- **Titles to clean up** — conservative fixes: web addresses, invisible spaces,
  broken accents, guests moved from the title to the artist, and known remixers
  added only where the field is empty. Stylized casing and ambiguous patterns
  are left alone. You see every change, untick what should stay as it is, and
  each one is checked again before anything is written.

![Collection screen: the four checks on the left with their counts, two copies of a recording side by side in the middle, and on the right what the merge does: cue points kept, a tag added, playlist positions taken over, both files left in place](docs/assets/duplicates.png)

### Performance history

*The problem:* you played a set that worked, and six months later you cannot
reconstruct it.

Syncbox archives your Rekordbox play history locally and groups it into
performances — surviving Rekordbox restarts and keeping overlapping sessions
apart. Short sets stay out of the way, one click from view, and your favorites
stay on top. When the event you had prepared was played that night, its name is one click away. A set copied
back from a USB stick lost its date: type it once. While Rekordbox is running
you get a live tracklist, and any performance can become an ordered Rekordbox
playlist, that you review before it is written.

![History screen: past sets rebuilt from the Rekordbox play history on the left, the timed tracklist of one of them in the middle, and on the right the playlist about to be created, with the track that stays out and the one that is streamed](docs/assets/history.png)

### Backups, logs and languages

Every change to Rekordbox is preceded by a timestamped backup. The recent ones
are all kept, the older ones thin out by themselves. In **Settings → Backups**,
Syncbox reads a backup in full, shows what going back to it would change, then
asks. It refuses a copy that is damaged or whose contents it cannot prove. The logs are in **Settings → General**. The
interface is available in **French and English**, and starts in the language of
your Mac.

## Your collection is safe

Your Rekordbox database is the one file a DJ cannot afford to lose. Every
change Syncbox makes to it goes through the same guarded path:

- Rekordbox must be **closed** — Syncbox refuses to write while it is running.
- A **timestamped backup** is taken before every change.
- You approve an **exact preview**, and that preview is re-validated at the
  moment of writing. If the database changed in between, the write is aborted
  rather than applied to stale data.
- **Duplicate merges keep the audio.** Removed database entries are soft-deleted.
  Event cleanup has a separate preview and asks for explicit consent if the
  Trash is unavailable. Back up your audio independently.
- Your **ordinary library files are never moved or renamed**.

The full pipeline is documented in
[docs/USER_GUIDE.md](docs/USER_GUIDE.md#rekordbox-write-safety).

## Install

1. Download `Syncbox-0.11.0-macos-arm64.dmg` from the
   [latest release](https://github.com/Adridot/syncbox/releases/tag/v0.11.0),
   open it, and drag `Syncbox.app` into your Applications folder. A `.zip` of
   the same build is published alongside it if you prefer.
2. Open it once. Because the app is ad-hoc signed rather than signed with an
   Apple Developer ID, macOS will block it. Open **System Settings → Privacy &
   Security**, choose **Open Anyway**, then confirm **Open**. Apple describes
   this exception in
   [Open a Mac app from an unknown developer](https://support.apple.com/guide/mac-help/mh40616/mac).
3. Fill in the first page. It asks for three things: your Rekordbox database
   (found by itself when it is in the usual
   `~/Library/Pioneer/rekordbox/master.db`), your music folder, and — only if
   you want the Spotify features — a free Spotify developer Client ID. The app
   walks you through creating one; it takes about five minutes.

## FAQ

<details>
<summary><b>Is there a Windows version?</b></summary>

Not today. Version 1 targets macOS 14+ on Apple Silicon only; Windows is
deferred to a future version.
</details>

<details>
<summary><b>Does it cost anything?</b></summary>

No. Syncbox is free and MIT-licensed.
</details>

<details>
<summary><b>Will it move or rename my music files?</b></summary>

No. Ordinary library files are never moved or renamed. There is exactly one
exception: if you keep a track that was staged for an event, it is moved into
`<music folder>/rekordbox/Collection/` when that event is removed, so it does
not disappear with the event.
</details>

<details>
<summary><b>Does it need my Spotify password?</b></summary>

No. Authorization happens in your own browser, on Spotify's site. Syncbox never
sees a password and never asks for a client secret. It requests read-only
access to your playlists — nothing else.
</details>

<details>
<summary><b>Do I need Spotify Premium?</b></summary>

Syncbox uses a Spotify developer application that you create and own. Spotify's
Development Mode requires the owner of that application to keep an active
Spotify Premium subscription, and limits it to five authorized users. Details
in [docs/PRIVACY.md](docs/PRIVACY.md).
</details>

<details>
<summary><b>Can I undo something?</b></summary>

Restore database changes from **Settings → Backups**. Syncbox creates a
recovery copy before writing. Restoring a database cannot recover deleted
audio. Duplicate merges leave all files in place.
</details>

<details>
<summary><b>Where does Syncbox keep my data?</b></summary>

Application data lives in `~/Library/Application Support/Syncbox`. Rekordbox
database backups live under `<music folder>/_syncbox/backups`. Nothing is
uploaded anywhere. Back up your audio files separately — Syncbox's backups
protect Rekordbox metadata, not your music.
</details>

<details>
<summary><b>Which Rekordbox versions work?</b></summary>

Syncbox reads and writes the local Rekordbox database used by Rekordbox 6 and
7. Release validation includes a walkthrough against Rekordbox 7.2.16 on a
disposable copy; the evidence is indexed in
[docs/POC-EVIDENCE.md](docs/POC-EVIDENCE.md).
</details>

<details>
<summary><b>How do I update?</b></summary>

Download the new release and replace the app. There is no auto-updater. Your
settings, backups and history are kept.
</details>

## Documentation

| Document | What's in it |
|---|---|
| [User guide](docs/USER_GUIDE.md) | Every screen, step by step, plus the write-safety rules |
| [Privacy](docs/PRIVACY.md) | What Spotify data is used, where it is stored, how to delete it |
| [Distribution](docs/DISTRIBUTION.md) | Release contract, build reproducibility, signing posture |
| [Specification](docs/SPEC-UNIFIED.md) | The product and architecture specification |
| [Validation evidence](docs/POC-EVIDENCE.md) | Release validation and historical proof-of-concept records |

## Contributing & support

- Something broken, or a question → [SUPPORT.md](SUPPORT.md)
- Want to build or change it → [CONTRIBUTING.md](CONTRIBUTING.md)
- Suspected vulnerability → [.github/SECURITY.md](.github/SECURITY.md), never a
  public issue

## Roadmap & current limits

- **Signing and notarization** — deferred. The app is ad-hoc signed, and
  credentials are held in a per-install encrypted store rather than the
  Keychain. OAuth tokens are never exported.
- **Windows** — deferred to a future version.
- **Automatic updates** — not implemented.
- **Optional acquisition** — purchase links remain first. The Deezer component
  is explicit, disabled by default, distributed separately, and requires a
  Premium credential kept in the encrypted store. YouTube and SoundCloud links
  of an event use a second add-on, off by default too. Only acquire music when your account and local law allow it.
- **Later** — previewing audio from your library, fingerprint-based duplicate
  detection, richer identifier enrichment.

## License

[MIT](LICENSE).

The packaged app bundles third-party components under their own licenses,
including [mutagen](https://github.com/quodlibet/mutagen) (GPL-2.0-or-later),
MPL-2.0 dependencies, and the PyInstaller bootloader under its GPL exception.
The separately distributed component carries deezer-py (GPL-3.0-or-later),
mutagen, streamrip's exact GPL-3.0-only license, its pinned source revision, a
source-availability notice, and its own dependency inventory. The generated
notices shipped with each release are authoritative; this summary is not a
legal-compliance claim.
