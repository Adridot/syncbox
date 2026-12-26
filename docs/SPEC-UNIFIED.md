# Syncbox — Unified Specification (SPEC-UNIFIED)

> **Purpose.** Current product and architecture specification for Syncbox v1. It consolidates the historical functional spec ([SPEC-01-syncbox.md](SPEC-01-syncbox.md)), architecture review ([SPEC-02-architecture.md](SPEC-02-architecture.md)), owner decisions, completed POCs, and the release contract in PROMPT-05-implementation.md. The exact release evidence and material official sources are maintained in _handoffs/final-release-closure.md. These historical pipeline documents were removed from the working tree on 2026-07-15 and remain available in git history.
>
> **Source of truth.** For architecture and product behavior, **this document is authoritative**, subject to the later owner override in §3.0 and the release gates in PROMPT-05. SPEC-01 and SPEC-02 are historical evidence and motivation only. The current source, tests, POC reports, and final release handoff decide any implementation or evidence question.
>
> **Scope/value.** OVERHAUL-01-valeur-features.md (2026-06-16, archived in git history) is the **record of value and product-scope decisions** (feature audit, candidates, journal). Its **target v1 scope is folded in here** (§4 domain model, §5.11–§5.13 invariants, §6.5/§6.12 architecture, §7.4 journal, §8 POC), arbitrated by two additional gates (2026-06-16, see §0). **SPEC-UNIFIED remains the consolidated architecture+product source of truth**; OVERHAUL-01 is authoritative only on the *what/value*, and is corrected where §10 research disproved it (Chromaprint license, cues/ANLZ attribution). Its v1/v2 split is **refined by Gates 1/2 (2026-06-16)**: **§7.4 below is authoritative on v1 scope** (the pre-Gate-2 lists in OVERHAUL-01 §1/§6/§7.2/§8 are historical).
>
> **Language.** English. The product keeps parallel English and French user-facing locales.

---

## 0. Decision Status

| Block | Status |
|---|---|
| Project magnitude | **Decided** — rewrite *from scratch* |
| Forks A, B, C, D | **Resolved** (§7.1). Tauri and the separate streamrip component are validated for local macOS Apple Silicon artifacts. Developer ID signing and notarization are explicitly deferred; they are not v1 POC gates. |
| Questions §10.1–§10.8 | **Decided** (§7.2), sourced + verified (Phase 2 adversarial review) |
| Questions §10.9 (UI/UX) & §10.10 (configurable matching) | **Implemented and tested, revised 2026-12** (§9): four places and the settings, one first page. Matching is fixed: its settings were never changed by anyone |
| Decisions D1–D25 | **Integrated** (§7.3) |
| SPEC-01 §9 non-negotiables | **Preserved** (§3), with reframing of the test contract |
| Product scope (OVERHAUL-01, 2026-06-16) | **Integrated** (§4, §5.11–§5.13, §6.5, §6.12, §7.4, §8). macOS v1 includes A1 Smart Fixes, optional B1 Deezer/streamrip acquisition, and B2 legal Track Matcher. A3 (spectral analysis) was removed in 2026-12: its verdict never influenced anything (§5.12). B1 returned `GO` on 2026-07-13 after a real full-track Deezer POC. A2/Chromaprint remains deferred. Event web-audio support is approved separately; see §5.7 and its release gates. |

---

## 1. Product Identity & Summary

Syncbox v1 is a **macOS 14+ Apple Silicon** desktop app with bundle identifier `io.github.adridot.syncbox`. Windows is deferred to v2 and Linux is out of scope. It maintains a DJ's **Rekordbox** collection, synchronizes read-only Spotify playlists, provides collection-health tools, keeps legal Beatport/Bandcamp purchase links primary, and can optionally run the separately distributed Deezer component after explicit enablement.

The guiding principle is safety: no `master.db` write while Rekordbox is running, a timestamped backup before every mutation, and reversible soft deletion. Ordinary library files are not moved. The sole v1 move is the explicit retained-event-track migration to `<storage_root>/rekordbox/Collection/` before event cleanup.

**Core value**: writing **in place** to `master.db` — MyTags + **smart playlists** (the “Event Imports” and the tagged library *are* Syncbox’s value). Without it, Syncbox would only be yet another Deezer downloader (see Fork A).

**What the rewrite fixes** vs the current app: paths hardcoded to the developer’s machine, double Spotify auth stack, double data layer + double settings store, fragile downloaded filename reconstruction, French-language cleanup heuristics, migrations that overwrite user edits. The **business core** (safety, ISRC/fuzzy matching, dedup, soft-delete, path resolution) is solid and is carried here as an **invariant contract** (§5).

---

## 2. Priorities & Drafting Principle

**Priorities, in order**: **(1) robustness/safety** (zero Rekordbox corruption) > **(2) light footprint** (small binary, low RAM, fast startup) > **(3) performance/responsiveness**, **with maintainability reintroduced as an equal guardrail** (explicit correction of SPEC-02, which set it aside). Concretely: a “chosen complexity” is retained only if it serves these axes **and** survives the question *“vs what already works, should this change happen?”*.

**Altitude principle (owner request).** This spec is **exhaustive on the WHAT** (invariants, domain model, non-negotiables, resolved forks, behavior contract) and **permissive on the HOW**: technical recommendations marked `reco` are **recommended, sourced defaults**, not mandates — the construction model remains free to choose better within the constraints. Only the **non-negotiables** (§3) and the **resolved forks** (§7.1) are binding.

**Minimal-design lens.** For each building block: (1) must it exist? (2) does the stdlib do it? (3) a native OS/platform feature? (4) an already installed dependency? (5) one line? (6) the minimum that works. Deliberate simplifications carry a `Minimal-design note` stating what is excluded and when to reconsider it.

---

## 3. Non-Negotiables (to respect no matter what)

### 3.0 — Syncbox v1 macOS owner override (2026-07-11)

This subsection is authoritative for Syncbox v1 and overrides conflicting text in sections 3–8.

- v1 targets macOS on Apple Silicon. Windows is deferred to v2, Linux remains out of scope, and v1 must not add unused Windows infrastructure.
- v1 is delivered without Developer ID signing or notarization. Apple Silicon executables retain the ad-hoc signatures required to run locally. Developer ID signing, notarization, stapling, auto-update, and Keychain integration are deferred. The encrypted local secret store remains the v1 storage path.
- The universal track-level `protected` rule is removed. File ownership is classified as `app_managed` (Syncbox working directories), `permanent_library` (`<storage_root>/rekordbox/`), or `external` (all other user-owned locations).
- Event deletion may remove reviewed app-managed event artifacts. Permanent library and external audio survive event deletion. Duplicate resolution, untagged removal and missing-entry removal preserve physical audio. Smart Fixes do not filter by file location.
- When an event is deleted, an app-managed staging track with another active MyTag other than the event MyTag is migrated to `<storage_root>/rekordbox/Collection/` before event cleanup. This is the only intentional v1 file-move exception.
- Windows validation, Developer ID signing, notarization, and Chromaprint are deferred rather than failed POCs. The authoritative nine-item v1 POC index is maintained in `docs/POC-EVIDENCE.md`.
- B1 Deezer/streamrip acquisition is included in macOS v1 after the 2026-07-13 Phase 5 `GO`. It is optional, OFF by default, Deezer-only, subordinate to B2 purchase links, and installed as a separate pinned component after explicit enablement. Artwork support exists only in this component. The base artifact must remain fully functional without any Deezer runtime and must not import or bundle streamrip at application boot.
- Event YouTube/SoundCloud acquisition and a focused FFmpeg runtime are approved only in a separately installed web-audio component. Distribution remains gated on complete notices and packaged verification. AcoustID/MusicBrainz enrichment, automatic cues, beatgrid editing, a cloud backend, and a mobile app remain deferred.
- Ponytail remains an implementation discipline, not an annotation system. No new Ponytail rationale markers may be added, and executable source must have zero such markers at overall completion.

### 3.1 — Rekordbox Safety

Block **any** mutation if `rekordbox` **or** `rekordboxAgent` is running (strict detection, anti-false-positive, “friendly” message **without PID, without `/Applications/` path, without `--type=` flag**). Mutation unit of work: assert RB closed + DB exists → **timestamped backup** → open → mutate → commit + invalidate snapshot cache; rollback + close on exception. Deletions = **reversible soft-delete**. **Load-bearing status integers** (256 = active, 258 = deleted, `rb_data_status`/`rb_local_*`) to reproduce **identically** (Rekordbox 6/7 sync semantics), otherwise the user’s sync may be corrupted. Restore snapshots the current DB first (itself reversible). All reads filter soft-deleted rows. **Every bulk write (Smart Fixes, §5.11) uses this same `_mutate` unit of work — no escape hatch.** **ANLZ boundary:** ordinary mutations and manual missing-file relinks do not edit ANLZ payloads; manual relink therefore requires explicit consent because cues, beatgrid, and waveform may desynchronize outside the `master.db` backup. Retained-event-track migration is the sole v1 exception: it enumerates and backs up every affected ANLZ file, changes only the PPTH path tag, verifies the non-PPTH payload, and rolls back on failure. Its copied private fixture gate passes with zero skips and unchanged sources, and Rekordbox 7.2.16 passed the required reopen, playback, cue, beatgrid, analysis, MyTag, playlist, Smart Fix, path, and ANLZ PPTH checks on disposable copies.

### 3.2 — Path Resolution (load-bearing)

A file **under `<storage_root>/rekordbox/…`** is stored **volume-relative** (`/<VolumeName>/…`); **everything else** is stored as **absolute** — otherwise Rekordbox displays “file could not be found”. Volume-relative and absolute are treated as **equal and hash-equal** (see memory `rekordbox-path-resolution`).

### 3.3 — Exact-path access and the retained-track exception

Handle the macOS TCC cloud-folder quirk through exact-path `Path.exists()` checks without parent-directory enumeration. Do not move ordinary library files. A retained app-managed event track carrying another active MyTag is the only v1 exception and must be migrated to `<storage_root>/rekordbox/Collection/` before event cleanup.

### 3.4 — Required Dependencies

`pyrekordbox` plus the inventoried local `sqlcipher3-wheels` CommonCrypto build for `master.db` (**writes `master.db`, cannot generally write ANLZ** — bounds reversibility, see §3.1/§5.1); Spotify Web API **OAuth PKCE** (read-only); `mutagen` (tags); and `rapidfuzz` (similarity). B1 uses streamrip and deezer-py only in the separate optional component; the base app must not depend on any Deezer acquisition package.

**v1 additions (OVERHAUL-01 scope)**: `urllib.parse` **stdlib** for B2 purchase links (§5.13, zero dependency and zero network on the app side). `fpcalc`/Chromaprint remains deferred to v2.

The owner accepted the inventoried non-permissive redistribution boundaries: mutagen GPL-2.0-or-later in the base; streamrip GPL-3.0-only and deezer-py GPL-3.0-or-later only in the optional component; the PyInstaller bootloader under GPL-2.0-or-later with its Bootloader exception; and the exact reviewed MPL-2.0 packages. Generated notices, exact versions, source locations, and license texts are mandatory in each artifact. Any additional unlisted copyleft dependency fails closed.

For the separately packaged event web-audio component, the owner approved on 2026-09-07: the focused FFmpeg/ffprobe LGPL-2.1-or-later build, the LAME 3.100 encoder under LGPL-2.0-or-later, and Deno with cooked-waker 5.0.0, smartstring 1.0.1, cssparser 0.36.0, cssparser-macros 0.6.1 and dtoa-short 0.3.5 under their inventoried MPL terms. The exact versions of FFmpeg and Deno are in `web-audio-component/native-lock.json`. The December 2026 update (FFmpeg 9.1, Deno 2.9.10) keeps these MPL packages at the same versions; webpki-roots and webpki-root-certs 1.0.12 left MPL for the permissive CDLA-Permissive-2.0. This approval is scoped to the web-audio component and still requires complete generated notices and exact sources before distribution. It does not imply the feature is already released.

### 3.5 — Local-first

No cloud backend; all application state in **local SQLite**; settings in a folder that survives updates. **Outgoing HTTPS** calls (Spotify/Deezer) preserved → embedded **CA bundle (`certifi`)** remains non-negotiable (≠ “no inbound server”).

### 3.6 — Protected Secrets at Rest

Spotify OAuth tokens **never in plaintext** (incompatible with open source). See §6.7 (two documented paths). Deezer ARL follows the same rule when optional B1 is enabled; no acquisition library may serialize it to disk.

### 3.7 — macOS v1 boundary

The validated v1 target is macOS 14+ on Apple Silicon. Keep platform boundaries clean, but do not add Windows implementation or packaging before v2. No v1 feature adds a native runtime to the base artifact; B1/streamrip remains a separate optional component installed only after explicit enablement. A2/`fpcalc` remains outside v1.

### 3.8 — FR/EN i18n

Maintained (structured, parallel locales; see memory `i18n-fr-en`).

### 3.9 — Behavior Contract = Invariants, Not Test Code

Observable guarantees (safety, matching, dedup, path resolution, soft-delete, and status transitions) are the reference and are enumerated in **§5**. The implementation tests these invariants in `sidecar/tests/`, the UI tests, Rust tests, lifecycle harnesses, and private real-Rekordbox harnesses; no historical test layout constrains the architecture.

---

## 4. Domain Model (Reusable, Tech-Agnostic Foundation)

Entities that survive regardless of the technology (details SPEC-01 §6):

- **Library source** — Spotify playlist followed *permanently*. Attributes: `spotify_playlist_id` (identity), name, `snapshot_id` (change detection), `tags` (default MyTags), `enabled`, `status` (`pending → synced`). Historical runs.
- **Library track** — 1 row per (source, spotify_track_id). Statuses: `new → matched|conflict|ready|imported`, plus `missing`, `removed_from_source`, `ignored`, `acquisition_failed`. Carries the Rekordbox link, `match_method`, `confidence`, `staging_file_path`, tags. A `missing`/`acquisition_failed` status exposes derived **purchase links** (B2, §5.13) — not persisted, computed at display time.
- **Event** — temporary import (wedding, party). Attributes: name, slug, `default_tag` (= name, **“Situation”** category), `spotify_playlist_id` (or `manual:<slug>`), folders, `status` (`pending → applied|partially_applied`). Tracks (`matched/ambiguous/missing/ready/applied/ignored/acquisition_failed`) + staging files.
- **B1 acquisition job** — optional macOS v1 Deezer acquisition after the Phase 5 `GO`. It covers all three scopes in one table. The implemented job lifecycle is `queued → running → downloaded|relinked|relink_blocked|relink_failed|failed`; repeated same-state updates are idempotent and every other transition is rejected. A successful library or event download also moves the track row to `ready`; a failed one moves it to `acquisition_failed`. B2 purchase links remain primary and available when B1 is disabled or fails.
- **Smart Fixes job** (A1, v1) — bulk metadata cleanup (extract artist/remixer from title, casing, stray characters/URLs, encoding). Cycle **`dry-run` (exact preview, no write) → `confirm` → `mutate`**. Writes `master.db` via `_mutate` (§3.1/§5.11). Reuses the **single D19 normalization** (§5.3) — which in turn improves fuzzy matching accuracy.
- **Rekordbox track** (non-persistent snapshot) — `content_id`, title, artist, isrc, durationMs, filePath, fileType, bitRate/sampleRate/bitDepth/fileSize, bpm, rating, analysed, cueCount, playlistCount, playlists (`{id, name, positions}`), tags with their ids, tagCount, `ownership`, `fileMissing`, and dateCreated. Ownership is informational and does not affect keeper choice or filter Smart Fixes. The snapshot is cached on the `(mtime,size)` fingerprint of `master.db(+wal)`.
- **MyTag** — Rekordbox tag system (categories → tags). “Situation” for events, “Genre” by default otherwise.
- **Duplicate group** — ≥2 identical (ISRC) or close (fuzzy) contents, with a *keeper*. Group identity = sorted set of contentIds. *(A2 dedup by audio fingerprint is deferred to v2; no integration is planned in v1 and the group key is unchanged.)*
- **Rekordbox backup** — a timestamped folder under `<storage_root>/_syncbox/backups/` with the database, sidecars and any included application and support files. Keep the N latest backups (default 20, 0 keeps everything) plus the newest backup in each of the last 48 occupied hourly, 30 daily, 12 weekly and 12 monthly buckets, as in 0.10.0. Preserve pinned recovery points. Rotate after successful completion only.
- **Performance** — a set rebuilt from the Rekordbox history. Name, favorite and hidden flags, and `played_on`: the real date of a set copied back from a USB stick, typed by the user, used for its place in the list and for the name of the exported playlist.
- **Settings** — Spotify client ID, two paths (`rekordbox_db_path`, `storage_root`), `backup_retention`, `language` (empty = the language of the system), and the two add-on switches. OAuth tokens and the Deezer ARL are never settings; they are stored only in encrypted secrets (§6.7).

**Storage layout**: `<storage_root>/rekordbox/{Collection, Collection manuelle}` is `permanent_library`; only audio under the Syncbox `events` and `inbox` working directories is `app_managed`; every other location is `external`. The application database lives in the OS application-data directory (§6.9).

---

## 5. Behavior Contract — Invariants to Reproduce

> These are the business rules, invariants, and edge cases that **must survive** regardless of technology. SPEC-01 §3 preserves historical detail; the current source and executable tests are authoritative evidence.
>
> The **numeric constants** cited below (weights, buckets, thresholds) come from
> SPEC-01 §3. They are constants of `matching.py`, not settings: a wrong or
> unsure match is settled track by track, in the interface (§9).

**5.1 Rekordbox safety** — see §3.1. The mutation guard strictly re-filters the process (path contains `/rekordbox.app/`·`/rekordboxagent.app/` or ends with `/rekordbox`·`/rekordboxagent` on macOS; `rekordbox.exe`·`rekordboxAgent.exe` on Windows). `rekordboxAgent` survives window closure → always checked. Take a backup before mutation. Defer rotation until the operation succeeds. Guard restore and startup recovery with exclusive application ownership and a closed Rekordbox. Verify the manifest at restore, close database handles before replacement and reopen workers against the new generation. See [recovery procedures](BACKEND-RECOVERY.md).

**Interrupted operations.** Before committing a duplicate merge, library import or event application, persist the proposed links and the expected collection state in Syncbox. On restart or retry, verify the collection through a fresh read-only connection. Publish only verified Syncbox links and associated statuses. Remove the journal in the same transaction. An exact unchanged collection permits discarding an uncommitted operation. Ambiguous results suspend conflicting writes and background publication until verification or explicit paired restore. `GET /api/status` describes the operation and says why it cannot be proven. When no proof is possible any more, the user can settle it: one answer per track on the current Rekordbox state, and only a track present with its tag, and for an event with its playlist, can be linked. This needs the Rekordbox database, not the music folder. Recovery never mutates Rekordbox, XML or audio.

**5.2 Path resolution** — see §3.2. `path_lookup_keys` emits raw / volume-resolved / expanduser / `.resolve()` / volume-relative forms so an absolute staging path matches a volume-relative DB row.

**5.3 Spotify → Rekordbox matching.** Consider local entries with available files. Reject contradictory edition labels before stripping title annotations. Compare ISRCs in uppercase without hyphens. An equal ISRC scores 100 unless editions conflict or the duration differs by more than 15 seconds and title similarity is below 82. Fuzzy matching rejects duration gaps over 15 seconds. The score is `title*0.52 + artist*0.36 + duration*0.12` with a threshold of 82 and an ambiguity margin of 6. Duration scores are 100 through 1,500 ms, 80 through 5,000 ms, 55 through 12,000 ms and 0 above. The shared D19 normalization folds Latin accents and case, preserves non-Latin text, removes bracketed annotations and expands `&` to `and`. Empty comparisons score zero. Recheck availability before writing. Only the user can replace an explicit choice.

**5.4 Duplicates and keeper.** Group by normalized ISRC or fuzzy artist and title. ISRC confidence is 99 for coherent groups and 60 for warnings. Fuzzy candidate thresholds are 0.87, or 0.93 for unknown duration, with confidence 80. Check the entire group before resolution. A missing duration, a spread over 2,000 ms, contradictory ISRCs, editions or metadata block resolution. Persist dismissals by sorted content IDs.
- **D5**: **suggested** keeper but **confirmation per group**; **remove 1-click bulk auto-resolve**.
- **D6** ranks available files first, followed by cue count, bitrate bucket, plays, creation date and stable content ID. Show the deciding criterion. A copy with cues must be retained. Block a merge if several copies have cues.
- **File safety** requires an exact current group and a readable keeper before and during the write. Replace every active playlist occurrence at its existing position. Merge MyTags, update library and event references, and soft-delete the other entries. Preserve all physical audio regardless of ownership. Any later disk cleanup is a separate operation outside this change.
- **Review (2026-12)**: one group at a time, copies side by side, the first that can be merged first. The review states the cue points, the tags gained, each playlist position taken over, the play count left behind and the files that stay, with those out of reach. Tags are compared by id. A copy that would replace a recording selected by the user (`replaces_selection`) cannot be reviewed; the engine refuses it too (`duplicate_selected_recording`).
- A retained copy must respect explicit local file selections and exact recording requirements on affected rows. Refuse an incompatible merge before changing the collection.
- **UX safety (fixes B10)**: the confirmation text for a destructive action reflects **exactly** the executed payload (never the opposite of the action).

**5.5 Acquisition.** The optional runner resolves one normalized ISRC to a numeric Deezer track ID and reports the real `track.download_path`; it does not implement metadata search or an ambiguity threshold. The job lifecycle is the bounded transition set in §4. Every output must be a regular file inside its per-job directory. Library and event downloads become `ready` staged rows that the existing guarded apply flow imports; failures become `acquisition_failed` and retain B2 links. Collection downloads remain in the acquisition directory and are offered by manual relink discovery. An immediate collection relink is attempted only when explicitly requested, uses the normal Rekordbox-running guard and ANLZ consent, and retains the output on `relink_blocked` or `relink_failed`.
- **D18**: use only the downloader's real output path; never reconstruct a filename.
- **Engine (B1, §6.5)**: **streamrip** is installed only as a separate optional component (git pin **v2.2.0** + exact commit), then invoked via a short-lived JSON runner. The base sidecar never imports streamrip. The runner reads the **real output path** from `track.download_path` (D18), carries ARL + folder per job, deletes the one-shot ARL file, and never writes `config.toml`. This component remains Deezer-only and contains no FFmpeg. Event YouTube/SoundCloud acquisition uses the separately enabled web-audio component (§5.7).
- **D20**: **never** use the `barcode` tag as ISRC (absent → `None`) (fixes B6).
- **Concurrency (fixes F2/F3)**: download→track correlation by **explicit identity** (resolved `track_id`), **never by list index**; **no shared mutable acquisition state** between concurrent jobs — ARL and `downloadPath` carried by **job/request**, not in process global.
- **Real progress (fixes F16)**: displayed progress derives from the **job SSE stream**, never from tone/status.

**5.6 Library sync.** Commit track changes, source metadata and history together per playlist. An unchanged Spotify snapshot still requires local reconciliation. Preserve ignored entries, valid ready rows, manual choices and refusals. Mark absent tracks `removed_from_source`. Reject responses after the account, database or source has changed or a newer operation supersedes them. Report changed, unchanged, failed and unattempted counts separately. Tag inspection distinguishes checked, unavailable, missing links and inapplicable rows. A selection can apply matched, ready and previously imported rows with existing MyTags. Import by the same path first. Automatic recording reuse requires compatible evidence under §5.3. An explicit local choice stores the path and SHA-256 digest. A changed or absent file requires another selection. Unfollowing preserves Rekordbox tracks and MyTags.

**5.7 Events.** 3 modes (from playlist / empty / by link). Unique atomic folder (`mkdir(exist_ok=False)`, slug collision → `-2`…). `default_tag` = event name (“Situation” category). Event matching: `ambiguous`→`ambiguous` (not `conflict`), no default tags; the user then picks one of the close recordings, or none, and that choice survives the next matching. Applying writes only what changed since the last time. Staging/claim for Spotify/manual rows: one file shared only between two tracks with the **same non-empty ISRC**. Direct provider links require verified same-item provenance, an ISRC-equal collection content, or an explicit local-file association instead. Apply: creates/repairs a **smart playlist** under “Event Imports”, restores the XML after commit. **Smart playlist**: `SmartList = "<playlistId>:<tagId>"` (operator 8 = contains); IDs > 2³¹ converted to **signed 32-bit** — **load-bearing**. RB write: new rows with **string ID** (mixed int+string PKs crash SQLAlchemy on flush); self-heal of a soft-deleted artist. Delete preview read **inside** the mutation session. **D10**: remove Live Import M3U8 (UI + `live_import.py` + route); always require RB closed and write the collection directly (eliminates B12). **D11/D23**: delete event **always with exact preview** + **guarded on `mutationAllowed`** like apply (fixes B11). **Cleanup (fixes T8/T12)**: event deletion removes its **disk artifacts** (staging folder, audio, `.xml.bak` snapshots) — no orphans. Event names and default tags must be unique across events after trimming, Unicode NFC normalization and case folding. Check creation, rename and application.

**Event link snapshots (2026-09-07).** Existing events accept Spotify/Deezer tracks, albums and playlists; YouTube videos and playlists, including YouTube Music album representations; and SoundCloud tracks and sets/albums. A video with playlist context requires an explicit scope choice. A bounded background worker resolves a persisted preview, keeping source order and disclosed unavailable entries. Confirmation atomically adds only selected entries as manual rows, deduplicates provider/item identity, and stores the result for replay. Removed/ignored items require explicit re-addition. Preview, dismissal and confirmation create no audio jobs and never write Rekordbox. Imports do not change the event's synchronized Spotify playlist.

Direct Deezer/YouTube/SoundCloud rows preserve the exact linked recording through matching, staging, acquisition, restart, apply and managed-file migration. Automatic reuse requires recorded same-item provenance plus a matching file hash or, failing that, an active local collection content with the same ISRC that passes the ISRC duration guard; apply re-verifies that ISRC before any Rekordbox write. Title/artist/duration similarity and staged-file metadata scoring never establish identity, so a remix (its own ISRC) never lands on its original. Explicit local selection records the selected path and hash. Spotify retains existing ISRC/fuzzy matching and automatic/manual Deezer association. Each acquisition job stores its provider, server-owned selector, effective item, actual final path, source quality, output properties and processing. The shared FIFO continues after per-item failures; published-output recovery verifies owner, selector and hash. Web audio requires its own enablement/component, independently of Deezer credentials. Spotify disconnect removes Spotify previews/provenance while preserving direct-source jobs and imports.

Previews are bounded to 1,000 entries, 100 catalogue pages, a 4 MiB stored manifest and a 120-second resolution budget; provider access failures and limits are explicit. Authenticated Spotify track hydration uses bounded individual requests with partial-result preservation and the existing anonymous title-only fallback. Spotify collections require a connected account with access to their items. Web acquisition prefers original/native supported audio, remuxes when possible, otherwise converts to MP3; complete short audio needs no artwork. Source and output quality are displayed separately. Ordinary Rekordbox apply/reapply guards remain mandatory.

**5.8 Untagged & Missing Files.** Untagged: 4 sorted categories **junk < dup_of_tagged < alt_version < review**. **D7**: replace personal-language junk patterns with **universal structural rules** (title still a `spotify:track:` stub, empty title, `rekordbox` artist); a Spotify streaming reference carries no tag by nature and is never listed; fix B5 (1-token artist, `song_key` must keep the full artist) and B7 (greedy `feat.` regex). **D15 owner override**: `delete_untagged` is ownership-neutral, performs only a reversible Rekordbox soft-delete, and never deletes audio. Missing Files: re-download (collection job) / re-link (ISRC score→100 then title/name ≥70, cap candidates, **bounded `rglob`** — fixes F11) / remove (soft-delete); re-link preserves cues/tags/playlists (cues in `master.db`; ANLZ limit §3.1). A file is **unreachable, not missing**, when its volume is not mounted (`drive_unplugged`), its storage root is absent (`storage_unavailable`) or reading it fails with anything else than “not found” (`file_unreadable`). It carries `unreachable: {reason, name}`, is left out of the `missing` count (`unreachable` in `/api/collection/summary`), and can be neither removed, from the untagged list either, nor downloaded: 409 with the reason. It can be replaced by hand. A replacement is a type Syncbox imports, or the type the entry already has. A file that came back refuses both (`file_is_back`). An empty folder left in `/Volumes` is not a mounted volume, for the storage root as well. Every write to Rekordbox from the Collection and History screens, a download that relinks included, needs the storage root. `POST /api/untagged/tag` requires the `fingerprint` given by `GET /api/untagged` (absent → 400, stale → 409).

**5.9 Spotify (auth and reads).** Use PKCE S256 with read-only playlist scopes and the temporary listener at `127.0.0.1:8765`. The API remains on port 8766. Claim one callback, perform the exchange outside the app lock and publish both tokens together only for the current unexpired attempt. Refresh preserves the stored refresh token when omitted. Allow four HTTP attempts and one refresh after a first 401. Honor the [Spotify rate limit guidance](https://developer.spotify.com/personal/documentation/web-api/concepts/rate-limits-personal). Stop immediately on `QUOTA_EXCEEDED`. For other 429s, wait only between attempts and return promptly for waits over 10 seconds. Other requests respect the shared cooldown. A 204 returns `{}`. Preserve the upstream status on errors.

**5.10 Settings, persistence, and backup/restore.** Settings are persisted in SQLite and are **never re-saved at startup**; defaults are applied when reading so stored credentials cannot be blanked. **Blank protection:** a credential update with an empty value preserves the stored value. Rekordbox and storage paths are validated. Settings JSON exports and all-data SQLite exports **exclude OAuth tokens entirely**; encryption at rest does not make a readable export safe. All-data export uses `VACUUM INTO` for one coherent file, and import validates and migrates a staged copy before atomic replacement while preserving a safety backup of the current database. The UI reads one canonical settings store.
- **Doctor (F9, KEEP v1)**: diagnostics center exposing the **inventory, restore and tiered retention of backups** (§4, §5.1) and access to **logs**. The mechanics live here (§5.1/§5.10); the UI surface is Settings: Backups, and General for the log (§9). No collection analysis (orphans/never-played) in v1 — deferred to v2 (§7.4).

**Decided cross-cutting bug fixes** (D14–D25, already integrated above or below): **D16** bulk tags as **delta add/remove** (never overwrite by union, fixes B3); **D17** distinct “applied with warnings” state (not red/error, fixes B8); **D22** restore `unignore` restores the **previous status** (not `new`, fixes B9); **D24** no auto-update (consistent with memory `no-auto-build-release`); **D25** remove dead tables/fields (`event_playlists`, `ProposalType.*_to_spotify`, unused tones); **D21** global reversibility preserved (soft-delete + backups + restore), **extended** to file trash (§6.9).

---

### Invariants of v1 Additions (OVERHAUL-01 scope)

> Same rules as above: observable behavior to reproduce, covered by new tests. Constants/thresholds to **calibrate in POC** (§8), not frozen here. Each addition carries a `Minimal-design note`.

**5.11 Smart Fixes (A1).** Use the strict `dry-run → confirm → mutate` cycle. The user may leave tracks out: a subset is accepted when it holds whole tracks, never a part of the changes of one track. A fix never repeats an artist who is already credited. Dry-run reads the cached snapshot without opening `master.db` for writing and remains available while Rekordbox is open. Execution revalidates the complete payload and the snapshot fingerprint, then uses the shared `_mutate` unit of work for the Rekordbox-running guard, timestamped backup, commit, cache invalidation, and rollback. Rules compose in a fixed order, omit no-ops, and reach a fixpoint. File ownership never filters metadata fixes. The exact preview and backup are the safeguards against overwriting user edits. The catalog remains fixed in v1; do not add a user rule engine.

**5.12 Fake-320 / fake-FLAC detection (A3) — removed in 2026-12.** Full classification was `NO-GO`: a cutoff alone cannot tell a transcode from a legitimate band-limited master. The conservative fallback that shipped decoded every duplicate to print `ok` or `incertain`, two values the keeper scale treated alike. It delayed the first list of duplicates by about a third of a second per file, brought three dependencies, and decided nothing. Reopening it requires new evidence that resolves the false positives.

**5.13 Legal Track Matcher (B2) — purchase links, pure read/display.** Consumes the already computed missing list (statuses `missing`/`acquisition_failed` only — `removed_from_source` excluded, §4); **writes nothing** (no `_mutate` txn, no backup required). Builds **deep search URLs** to **Beatport** and **Bandcamp** by **pure templating** (`urllib.parse.quote`, stdlib) from `artist+title` **normalized via D19/§5.3** (no ad-hoc normalization). **No network call from the app**: the user’s browser opens the URL → **§3.5/certifi not involved, §3.6/secrets not involved**. **Explicit ban** on any fetch/scraping/URL resolution on sidecar side (would reactivate §3.5 and run into Beatport anti-bot 403). **FIXED catalog** (build constant, **not a §4 model entity**): literal list `{name, template_url}` (Beatport, Bandcamp) — **no user editor** in v1, **no network probe** (consistent with §3.5: the app contacts no store). Two failure modes, **both boundary-safe** (B2 = pure read, never corruption): (a) **store disappears** ⇒ **remove its entry** in the next build ⇒ button **absent** (*Juno Download closed on 2026-06-01*); (b) **URL format stale but store alive** ⇒ URL lands at worst on a generic page. Maintaining the catalog = **edit the build list**, not the code. Button labels in parallel `en.ts`/`fr.ts` (§3.8). Template robustness validated in POC #7 (§8). *(Minimal-design note: stdlib is enough (~5 lines); **fixed 2-store catalog, no user editor in v1** — adding a store = adding an entry if a DJ asks for it; no Beatport v4 API (de facto closed portal) and no third-party aggregator; **iTunes Search API upgrade = out of v1 / v2 only** (would reactivate §3.5, non-negotiable network re-validation required), marked “AAC 256k” if exact price+link is ever required. **In v1, B2 makes STRICTLY no network call.**)*

---

## 6. Target Architecture (Decided)

Optimized for safety first, then footprint and responsiveness, with maintainability as a guardrail. The v1 runtime and release target is macOS 14+ on Apple Silicon; Windows remains a v2 concern. Material current sources are recorded in the phase and final-release handoffs.

### 6.1 Overview

```
┌──────────────────────────────────────────────────────────────┐
│  SHELL: Tauri v2 (Rust, native WKWebView on macOS)            │   Fork B
│   • hosts the web UI (Vue 3)                                  │
│   • spawns + SUPERVISES the Python sidecar (bounded restart,  │
│     tree-kill, single-instance)                               │
│   • signs the sidecar binary (POC #1, macOS)                  │
└───────────────┬───────────────────────────┬──────────────────┘
                │ HTTP REST + SSE            │ spawn + lifecycle
                │ (127.0.0.1, loopback)      │ (clean shutdown → tree-kill)
                ▼                            ▼
   ┌────────────────────────┐   ┌────────────────────────────────────┐
   │ UI: Vue 3 (retained)   │   │ Python SIDECAR (minimal HTTP+SSE)   │   Fork C
   │  • ONE reactive cache  │   │  • Starlette + sse-starlette        │
   │    layer (converged)   │   │    (NOT FastAPI/Pydantic v2)        │
   │  • 1 canonical jobs    │   │  • pyrekordbox → master.db (MIT)    │   Fork A
   │    SSE stream          │   │  • SQLite app + user_ver migrations │
   │  • FR/EN i18n          │   │  • Spotify OAuth PKCE (fixed port)  │
   └────────────────────────┘   │  • [opt., default OFF] Deezer       │   Fork D
                                  │    acquisition (pinned, isolated lib)│
                                  └────────────────────────────────────┘
   Safety (non-negotiable): “RB closed” guard, backup before mutation,
   soft-delete, OS trash (fallback §6.9), path resolution.
```

**What changes vs the current app**: Electron→**Tauri** (shell ~3–10 MB vs 100–150 MB); FastAPI/uvicorn→minimal **Starlette+sse-starlette**; external Deemix process→**optional embedded lib**; double data layer→**one only**; double settings store→**one source**; filename reconstruction→**real path**; ad-hoc migrations→**versioned**; plaintext tokens→**encrypted**.
**What does not change**: Python + pyrekordbox for Rekordbox; Vue UI; **localhost HTTP + SSE**; the safety backbone; the domain model.

> Minimal-design note: final size is **dominated by the Python sidecar** (non-excludable numpy + sqlcipher3 ≈ 95–120 MB), not by the shell. Tauri’s shell gain (~140 MB) is real but secondary; the **real size lever** is the sidecar (measure POC #2). Do not oversell the “−140 MB”.
>
> Minimal-design note: **v1 additions budget**: A1 Smart Fixes and B2 Track Matcher = **0 MB** (pyrekordbox/stdlib already there); **A2 fingerprint dedup = 0 MB in v1 because deferred** (otherwise `fpcalc` +~1.8-2.6 MB **LGPL 2.1** to notarize). We deliberately avoid heavy bars: **FFmpeg in the base bundle** (excluded; the approved event web-audio runtime is downloaded separately) and ML (rejected).

### 6.2 Shell — Tauri v2 (Fork B)

Tauri v2 (MIT/Apache-2.0) is the validated v1 shell. It packages the frozen sidecar as an application resource and serves SSE over loopback HTTP in WKWebView, never through the `tauri://` custom protocol. Source, frozen, embedded, packaged, and public-download lifecycle tests pass on 0.2.2, including the split 8766 API/SSE and temporary 8765 OAuth callback ports. The packaged WKWebView walkthrough and SSE behavior also pass. Electron is not an active fallback.

The v1 distribution contract uses ad-hoc signing only. Developer ID signing, hardened-runtime entitlements, notarization, stapling, and any post-bundle signing pipeline are deferred to v2 and are not implemented or claimed by the current build.

### 6.3 Python Sidecar & HTTP+SSE Transport (Fork C)

`reco` **Starlette + `sse-starlette`**, served by **uvicorn 1 worker launched programmatically in the main asyncio loop**. We **keep localhost HTTP REST + SSE** (decided decision) and **reject JSON-RPC stdio**. We **remove FastAPI/Pydantic v2** (documented cause of cold start; uvicorn multi-worker bug under PyInstaller is avoided with 1 worker).

**Transport requirements.** The permanent API/SSE server binds only `127.0.0.1:8766` and restricts origins to the loopback regex `http://(127.0.0.1|localhost):\d+` plus the measured Tauri origins, with `allow_credentials=False`. The OAuth callback is not exposed by that server; §6.10 owns a separate temporary `127.0.0.1:8765` listener. SSE generators must close cleanly under a bounded graceful timeout.

**One lock, never held while waiting.** A single lock guards the app database and the snapshot cache. No handler makes a network request, downloads, or decodes audio while holding it: it reads, releases, works, then takes the lock again to store. A sync or a download must never freeze the interface.

**Every failure is an answer.** Errors are JSON with a stable `error` code: 423 `mutation_blocked`, 409 `stale_snapshot` / `conflict`, 428 `consent_required`, 502 `provider_unreachable` / `spotify_api_error`, 500 `internal_error` (logged with its trace). Only the absence of an answer means that the engine is down.

**Transport conditions.** Launch uvicorn **in the main asyncio loop** so `sse-starlette` shutdown remains correct. Use a single reactive UI cache layer and one **canonical jobs SSE stream**.

> Minimal-design note: Starlette is sufficient for the loopback routes and one SSE stream. The v1 POC covers PyInstaller cold start and EventSource in the packaged macOS WKWebView. WebView2 validation belongs to deferred Windows v2.

### 6.4 Rekordbox Write (Fork A)

**Write `master.db` in place, without XML mode.** (SPEC-02’s “A2” label was ambiguous and is abandoned.) MyTags, smart playlists, and in-place update are preserved. Safety relies entirely on the §3.1/§5.1 backbone. pyrekordbox is the current mature implementation path; Rekordbox's SQLCipher key is a public constant, not an access-control secret.

> Minimal-design note: no optional “XML export” mode (XML carries neither MyTags nor smart playlists, RB import is additive/buggy — it would amputate the product core). Add only if a non-destructive “bridge” use case emerges.

### 6.5 Acquisition — B2 primary, optional B1 in macOS v1

**Current macOS v1 default path:** **Legal path (B2, default, §5.13)** — Track Matcher: lists missing tracks + **purchase links** Beatport/Bandcamp (search URLs, **stdlib, zero network on app side**). Highlighted as ToS-clean alternative. The UI exposes a single purchase action per missing track; when several providers are available, that action opens the provider choices.

**Optional B1 path:** Phase 5 returned `GO` on 2026-07-13 after a real full-track Deezer POC with a local one-shot Premium ARL. B1 is included for macOS v1 only as an optional, Deezer-only module that is OFF by default and requires explicit enablement plus ARL entry. It is never on the critical `master.db` write path; collection relink failures retain the downloaded file and surface a blocked state instead of deleting the output.
   - **GPL confinement — hard, testable clause**: streamrip is **GPL-3.0-only**. The base sidecar **NEVER imports streamrip at boot** and the base distribution artifact must not include streamrip or deemix-fork code. streamrip is installed as a separate, pinned optional component after explicit enablement and is invoked through a short-lived subprocess runner with JSON output. The base distributed app remains functional without the component; only the optional component loads GPL code after activation. Same rule for deemix-fork if ever used as a fallback.

**Acquisition library = streamrip, Deezer-only.** The exact upstream source and commit are recorded in the component inventory and Phase 5 handoff.
- **streamrip component**: pin git **v2.2.0** at exact commit `189acda489927719aa8591f6acdd7d67aecf929b` — **NOT PyPI 2.1.0**. The dedicated runner uses the proven API path `Config.defaults()` per job → `client.login()` → `PendingSingle.resolve()` → `track.rip()` → **`track.download_path`** (D18 without filename reconstruction). `Config` per job ⇒ **zero global state** (fixes F2/F3). ARL is passed through an encrypted secret to a one-shot `0600` temp file consumed by the runner, then cleared from memory as soon as practical. **Hard TLS clause (testable, mirror §3.6)**: certifi is pinned and TLS verification must remain enabled.
- **Artwork**: streamrip only needs Pillow to resize or convert a cover, which Syncbox never asks for: the component ships without it. It enables streamrip artwork handling and verifies that cover art is embedded in the resulting audio metadata. A real one-shot-credential rerun passed in the source, exact frozen component, installed-component, and packaged-host lanes; each lane verified the embedded JPEG through Mutagen and Pillow.
- **Generic streamrip CLI remains excluded**: Syncbox does not call the human CLI output. It calls the dedicated JSON runner so the real output path comes from streamrip internals instead of reconstructed filenames.
- **deemix-fork (vietsman) = documented fallback only if streamrip breaks later**: no v1 implementation unless streamrip becomes unmaintainable or fails a future bump POC. **Dominant risk**: the streamrip internal API is fragile to upgrades → **strict commit pin + integration tests surviving a bump** (maintainability guardrail §2).

**Event web audio (approved 2026-09-07):** YouTube, YouTube Music and public SoundCloud metadata/audio use a separate component containing pinned yt-dlp/EJS, Deno, and focused audio-only FFmpeg/LAME. The base sidecar imports none of these dependencies. Metadata previews never download audio. The complete Deno/native license inventory was verified on 2026-09-07; distribution still requires publishing the packaged archive as the release asset named in its manifest.

**Validated gate (POC #5).** The Phase 5 rerun proved a full-track Deezer download on macOS Apple Silicon with a real Premium ARL. The final-artifact rerun resolved ISRC `USQX91300105` to Deezer track id `67238732`, matched the `337 s` catalogue duration with a measured duration of `337.56 s`, used the real `track.download_path`, produced a `13,540,687`-byte MP3, and verified an embedded 500x500 JPEG cover in every source/frozen/installed/Tauri-host lane before cleanup. The byte-identical public optional asset then passed scanner and packaged installation/runtime checks. B1 downloads by numeric Deezer ID resolved from ISRC, never by short URL (#865). The base contains no streamrip distribution, Deezer runtime, or real ARL.

### 6.6 Lifecycle & Supervision (§10.8)

`reco` **homegrown supervisor in the Tauri process**: loop on sidecar exit events (Shell plugin + `async_runtime`), **bounded restart** (~N=3, backoff 1/2/4 s), then emit a **`backend-down`** event to the UI (fixes F13/F14: counter exhaustion **is** the “backend unavailable” signal). Manual “Restart” button after exhaustion. **Anti-double-instance** via the official single-instance plugin.

**Lifecycle requirements.** Tree termination remains critical: killing only the PyInstaller bootstrap can orphan the worker and its permanent port 8766. The shell uses the macOS process group, a graceful `/shutdown` handshake, then bounded TERM/KILL fallbacks. Intent is an internal flag, never inferred from an exit code. Child output is always consumed. Shutdown must release permanent port 8766 and any active temporary callback on 8765; single-instance callbacks never spawn a second sidecar.

### 6.7 Secrets at Rest (§10.4)

The owner selected the unsigned-v1 path: a dedicated SQLCipher secret store built against Apple CommonCrypto. Spotify access and refresh tokens and the optional Deezer ARL use this encrypted store. Its separate key file is created with mode `0600`; blank credential updates preserve existing encrypted values. Secrets never appear in settings JSON, SQLite exports, logs, screenshots, fixtures, command-line arguments, or streamrip `config.toml`. The ARL is exposed to the optional runner only through a one-shot `0600` file that is deleted after use. The application data directory remains `~/Library/Application Support/Syncbox`, so the bundle-identifier change does not relocate the store. Keychain integration remains deferred with Developer ID signing and notarization.

### 6.8 Schema Migrations (§10.5)

`reco` native **`PRAGMA user_version` + ordered SQL scripts** (`0001_*.sql`…) applied via stdlib `sqlite3`, **zero dependency**. Each migration in an **explicit transaction** (`BEGIN`/`COMMIT` driven — **never** `executescript` combined with `autocommit=False`). **The seed becomes migration `0001`** → mechanically removes re-seeding at every boot (fixes **B4**). Replaces the current application table `schema_migrations` with the native slot.

> Minimal-design note: ~18 tables, single user, local-first → yoyo/Alembic do not justify their dependency and packaging cost. There is no rollback/downgrade path; the timestamped backup is the safety net. The migrated application database is separate from the encrypted secret store and from `master.db`.

### 6.9 Multi-OS Abstraction (§10.6, D2, D12)

`reco` **`psutil`** (already bundled via pyrekordbox) for RB process detection + **`send2trash`** for trash + **stdlib** (`os`/`pathlib`/`sys`) for paths. RB detection: reimplement the **strict §5.1 filter** on top of `psutil` (catch `NoSuchProcess`/`AccessDenied`/`ZombieProcess`), not pyrekordbox’s lax function. System paths: app data folder `~/Library/Application Support/Syncbox` (macOS) vs `%APPDATA%/Syncbox` (Windows); Rekordbox DB location per OS; volume resolution (`/Volumes` macOS vs Windows letters) for the volume-relative/absolute rule.

**File deletion — owner decision (sourced, send2trash #80/#2).** On **cloud folders (Dropbox) and exFAT**, OS trash fails (~50% `OSError`) or deletes permanently. **Selected behavior: try OS trash; on failure, permanent deletion — preceded by a UI WARNING requiring prior EXPLICIT CONSENT** (audio will be irreversibly lost on this volume). No after-the-fact notification: consent is requested **before** unlink. The **DB always remains reversible** (backup + soft-delete); only **audio** is irreversibly lost on these volumes. File deletion **only after successful commit** (§5.4).

> Minimal-design note: no Tauri trash plugin (Rust crate on shell side → breaks the Python sidecar “delete-after-commit” ordering); no application `.trash` (moving a file on cloud can also fail TCC **and** contradicts “never move files”). Add application trash **only** if a multi-volume **non-cloud** use case emerges where `send2trash` fails **and** intra-volume move is safe (TCC OK). POC: exact `master.db` path formats on Windows (letter/UNC/Pioneer volume-relative).

### 6.10 Spotify OAuth Callback (§10.7)

Register exactly `http://127.0.0.1:8765/callback` in the Spotify dashboard. Authorization Code with PKCE S256 is the only flow and never uses a client secret. The authorize and token requests both use the same hard-coded redirect URI; neither Host nor any incoming header may derive it.

The long-lived API/SSE server stays on `127.0.0.1:8766`. Starting authorization synchronously pre-binds an access-log-free Starlette/Uvicorn listener on `127.0.0.1:8765` before the URL is returned. A forged or missing state is rejected without cancelling the valid attempt. Success, correct-state denial, another terminal error, timeout, explicit disconnect, or process shutdown closes the listener and releases 8765. A foreign listener on 8765 causes only an actionable authorization error; Syncbox never probes, stops, or replaces it, and the permanent API remains healthy.

The callback port never rotates because Spotify requires the registered URI to match exactly. Re-authorizing renews state, verifier, and timeout while reusing an already active callback listener. Callback query strings are never access-logged, and every callback response is `no-store`.

### 6.11 Sidecar Packaging

`reco` **PyInstaller `--onedir`** (not `--onefile`: re-extraction at each startup → slow cold start, and unstable extraction path harmful to secrets). **Empirically measure** (POC #2) size + cold start on the real venv (numpy + sqlcipher3 + pyrekordbox + downloader); **Nuitka** only if measurement shows a decisive gain. `sqlcipher3-wheels` is built from the inventoried local source fork against Apple CommonCrypto; the distributed app requires no external compiler or crypto library. **Single-source** application version (one canonical source injected at build — closes T13 skew).

> Minimal-design note: Nuitka remains unnecessary after measurement. PyInstaller `onedir` is the validated path, with deterministic packaging around its output. The stable bundle resource path supports the CommonCrypto secret store. PyOxidizer and packager replacement are out of scope.

### 6.12 Advanced Hygiene — Place of v1 Additions A1/B2 (B1 acquisition/sourcing is handled in §6.5)

Two v1 additions live **in the Python sidecar**, without a new shell or service. Placement and isolation:
- **A1 Smart Fixes (§5.11)** — business module on **pyrekordbox** (already there). Bulk write **only** through the `_mutate` unit of work (§3.1); no new dependency. filter→dry-run→confirm→mutate pattern (ref. `rekordbox-bulk-edit`).
- **B2 Legal Track Matcher (§5.13)** — pure **stdlib URL builder** (`urllib.parse`), with no app-side network call, dependency, or secret. The UI exposes purchase buttons for missing tracks.
- **A2 fingerprint dedup — deferred to v2**: any future `fpcalc` integration first requires a measured residual missed by ISRC+fuzzy and a complete native-binary distribution review.

> Minimal-design note: none of these additions introduces a shell, inbound network service, or generic rule engine. A1/B2 = 0 MB; **A2 = 0 MB (deferred to v2 — no integration planned in v1)**.


---

## 7. Consolidated Decision Journal (Traceable)

### 7.1 Forks A–D — Decided, Single Wording

| Fork | Decision (single, unambiguous) | Status | Ref. |
|---|---|---|---|
| **A — RB write** | **`master.db` in place, without XML mode** (the former double-meaning “A2” is abandoned) | **Decided** | §6.4 |
| **B — Shell** | **Tauri v2** for macOS Apple Silicon; Electron is not an active fallback | **Validated locally**; Developer ID/notarization deferred | §6.2 |
| **C — Transport** | **Keep localhost HTTP + SSE** (Starlette+sse-starlette, uvicorn 1 worker); **reject JSON-RPC stdio** | **Decided** | §6.3 |
| **D — Acquisition** | **Optional module, OFF by default**, with B2 purchase links kept primary. streamrip is a separately distributed component pinned to v2.2.0 and an exact commit; the library/collection acquisition interface remains Deezer-only. Events additionally have approved exact-source Deezer/YouTube/SoundCloud selectors and a separate web-audio component, pending its distribution gates. Deemix remains a documented fallback only. | **Resolved** (full-track, artwork, packaged-boundary, notice, publication, and public download-back gates pass) | §6.5 |

### 7.2 Answers to the 10 §10 Questions

| § | Question | Decided answer |
|---|---|---|
| 10.1 | Target stack | Tauri v2 + Vue UI + Python sidecar (Starlette HTTP+SSE) + pyrekordbox. §6 |
| 10.2 | Deezer acquisition | Optional module, **OFF by default**; streamrip is a separate self-contained component pinned to v2.2.0 and the exact commit. Full-track, source/frozen/installed/packaged artwork, lifecycle, base-exclusion, license, controlled local archive/scanner, exact two-root equality, publication, and public download-back gates pass. §6.5 |
| 10.3 | Data layer / source of truth | **Convergence**: one UI cache layer + one canonical SSE stream + one settings store. §6.3, §5.10 |
| 10.4 | Secrets at rest | Owner-selected SQLCipher store using Apple CommonCrypto for unsigned v1; Keychain deferred. §6.7 |
| 10.5 | Schema migration | `PRAGMA user_version` + stdlib SQL scripts; seed = migration 0001. §6.8 |
| 10.6 | Multi-OS abstraction | `psutil` (process) + `send2trash` (trash, deletion+warning fallback) + stdlib (paths). §6.9 |
| 10.7 | OAuth callback | Exact temporary `127.0.0.1:8765/callback`, hard-coded redirect URI, PKCE; permanent API/SSE on 8766. §6.10 |
| 10.8 | Robustness / supervision | Homegrown Tauri supervisor (bounded restart + `backend-down`), critical tree-kill, single-instance. §6.6 |
| 10.9 | UI/UX | **Implemented and tested, revised 2026-12**: four places and the settings, each one opening on what is left to do, and one first page. §9 |
| 10.10 | Configurable matching | **Removed 2026-12**: the threshold, the margin, the weights and the ISRC policy are constants. ISRC settles 98 % of the real matches; the others are settled track by track. §9 |

### 7.3 Decisions D1–D25 — Integration

| # | Status | Integrated in |
|---|---|---|
| D1 open-source / remove personal paths | CHANGE | §1, §2 (configurable, secrets hygiene) |
| D2 macOS+Windows | CHANGE | §6.9 |
| D3 Spotify PKCE only | SIMPLIFY | §5.9, §6.10 |
| D4 acquisition | RESOLVED (= Fork D) | §6.5 |
| D5 dedup confirmation per group | CHANGE | §5.4 |
| D6 keeper explicit scale, quality=bitrate, then cue points and plays | CHANGE | §5.4 |
| D7 untagged structural rules | KEEP-BUT-FIX (no user pattern) | §5.8 |
| D8 remove cleanup CLI script | REMOVE | (covered by Duplicates+Untagged) |
| D9 remove `tag_rules` | REMOVE | §5.6 |
| D10 remove Live Import M3U8 | REMOVE | §5.7 |
| D11 delete event with preview | CHANGE | §5.7 |
| D12 OS trash | CHANGE | §6.9 |
| D13 FR/EN i18n | KEEP | §3.8 |
| D14 re-download threshold 70/85 | KEEP-BUT-FIX | §5.5 |
| D15 `delete_untagged` protection | OWNER OVERRIDE: ownership-neutral soft-delete, audio untouched | §3.0, §5.8 |
| D16 bulk tags delta | KEEP-BUT-FIX | §5.10 |
| D17 apply with warnings | KEEP-BUT-FIX | §5.10 |
| D18 real output path | CHANGE | §5.5, §6.5 |
| D19 single normalization | SIMPLIFY | §5.3 |
| D20 ISRC fallback barcode | REMOVE | §5.5 |
| D21 global reversibility (+trash) | KEEP | §5.10, §6.9 |
| D22 restore unignore | KEEP-BUT-FIX | §5.10 |
| D23 RB guard on delete event | KEEP-BUT-FIX | §5.7 |
| D24 remove auto-update | REMOVE | §5.10 |
| D25 dead tables/fields | REMOVE | §5.10 |

### 7.4 OVERHAUL-01 Scope — v1 Additions & Deferred Items (Gate 1/2, 2026-06-16)

| # | Status | Integrated in |
|---|---|---|
| A1 Smart Fixes (metadata cleanup) | **ADD v1** | §4 (Smart Fixes job), §5.11, §6.12 |
| A2 fingerprint dedup (Chromaprint) | **DEFERRED to v2** (narrow residual + native binary, no v1 integration) | §4, §6.12 |
| A3 fake-320/FLAC detection | **REMOVED 2026-12**: full classification `NO-GO`, and the fallback decided nothing | §5.12 |
| B1 streamrip backend (Deezer-only) | **ADD v1** after Phase 5 `GO`: optional OFF by default, exact pinned component, artwork support, encrypted one-shot ARL, and no Deezer runtime in the base. Event web audio is approved separately, subject to release gates | §5.5, §6.5, §7.1, _handoffs/phase-05-b1-acquisition.md (archived) |
| B2 Legal Track Matcher (ISRC purchase links) | **ADD v1** | §4, §5.13, §6.5/§6.12, POC evidence archived in git history, indexed in [POC-EVIDENCE.md](POC-EVIDENCE.md) |
| D7 structural untagged | already decided (KEEP-BUT-FIX) | §5.8 |

> **Unchanged KEEP v1 corpus** (OVERHAUL-01 §7.2: F1 Spotify sync, F2 ISRC+fuzzy Match, F4 simplified Events, F5 Duplicates, F6 Missing Files, F7 Untagged/D7, **F8 Safety/Backup** (OVERHAUL verdict “cover ANLZ” **corrected Gate-1** → documented ANLZ limit, §3.1/§5.1), **F9 Doctor** — diagnostics + backup management/rotation + logs, mechanics §5.1/§5.10, UI surface §9 —, F10 Settings/i18n) — carried by §3/§5, not re-debated here. (**F3 Acquisition = B2 primary + optional B1 Deezer in macOS v1** after the Phase 5 `GO`.)
> OVERHAUL-01 §7.3 exclusions preserved (local energy/key/vocal analysis, harmonic set-prep, ReplayGain, auto-cues, cross-app conversion, mobile/cloud, beatgrid editing, playable streaming). v2/SHOULD: A2 fingerprint, A4 keeper-merge, A5 ISRC enrichment (AcoustID→MusicBrainz), F1 Doctor analytics (orphans/never-played), E1 setlist export. Event web-audio support now has its own approved component boundary.

---

## 8. De-risking Order (POC Before Any Commitment)

1. **Signing/notarization** — closed by scope: v1 is ad-hoc signed, with no Developer ID, notarization, or Gatekeeper-trust claim.
2. **Process lifecycle** — `GO`: source, frozen, embedded, and packaged lanes validate process-group termination, clean SQLCipher shutdown, 1/2/4-second restart exhaustion, manual recovery, single instance, foreign/stale listeners, no orphan, and release of ports 8766 and 8765.
3. **Real bundle size + cold start** — measured with PyInstaller `onedir` and CommonCrypto SQLCipher. Exact final sizes belong to the final release handoff; packager replacement is not justified.
4. **Packaged WKWebView/SSE** — `GO` on the local and publicly downloaded 0.2.2 artifact. WebView2 remains deferred with Windows v2.
5. **Real Rekordbox fidelity** — `GO`: the ten-node private harness, retained-event migration harness, and Smart Fix copied-fixture node pass with zero skips and unchanged sources. The owner-approved Rekordbox 7.2.16 CommonCrypto disposable-copy walkthrough also passed and the untouched live directory was restored exactly.
6. **Acquisition B1** — `GO` for the full-track, artwork, and packaged boundary. Source, exact frozen, installed, and packaged lanes verify the embedded cover. FFmpeg remains outside the base and Deezer bundles; the separate event web-audio artifact has its own notice and packaged-workflow gates.
7. **A3** — full classifier `NO-GO`; its fallback was removed (§5.12).
8. **B2 purchase links** — `GO` for browser-only Beatport/Bandcamp templates and the removed-store fallback. A2 fingerprint dedup remains deferred to v2.
9. **A1 Smart Fixes** — `GO`: dry-run equals the executed payload, fixed composition is deterministic and idempotent, ownership is neutral, `_mutate` is mandatory, and stale snapshots abort before writing.

---

## 9. Implemented Design Decisions

### Track previews

One player serves all track covers, including individual version choices.
Starting a preview stops the previous one. Playing a candidate does not select
it. Playback ends after 30 seconds, at the end of the track or on navigation.
Playlist artwork remains a navigation control.

Local audio takes precedence. The webview requests byte ranges from
`GET /api/previews/local/{scope}/{ref}` with a collection content ID or
a ready event or library row ID. The endpoint accepts no file path. For a
Deezer item, use the catalogue preview from search or resolve the exact ID
with `GET /api/previews/deezer/{item}` on demand. No anonymous stream or
cross-catalogue substitution is used for Spotify, YouTube or SoundCloud.

### Collection and event workflows

Gate 1 delegated two questions. Both were answered in v1, then revised in
2026-12 from six months of real use:

- **§10.9 — UI/UX.** One window with Events (the gigs
  to prepare), History (the gigs played), Library (the followed playlists),
  Collection (four checks), Settings (music services, folders, backups, general).
  - Events opens on the previous event and track when available. Pinned events
    come first. Within each group: upcoming dates, nearest first, then past
    ones, latest first, then undated events, newest first. A night lasts until local noon on the next day. Dates are optional.
  - Event tracks keep insertion order across applications. A side panel
    holds the actions for one track. Searches and filters survive event
    switches within the session. The last event and track are local to the Mac.
  - Mint highlights the next action. Amber marks decisions, blue marks
    downloads and red marks failures or removal. Each state also has a label.
  - The manual version shortlist keeps the linked recording and local files
    with the same normalized title and artist in view, even for long edits.
    This display ranking has no effect on automatic matching.
  - A track shows its source, file, collection entry, analysis and event tag
    apart (`GET …/tracks/{id}/facts`). `null` means not checked, never "no".
  - The downloads panel starts nothing by itself. Trying again takes only the
    failed tracks. Links not added yet are local to the Mac: an identifier for
    those the engine has, the address for the others.
  - The files of the event folder that nothing uses are named
    (`GET …/unlisted`, a read) and go to the trash only when asked
    (`POST …/unlisted/trash`, which checks each name again, and with the `mark`
    of the list that the file was not replaced since). A file
    that a collection entry, another event or the library plays is not named,
    and none is while the collection cannot be read.
  - History lists the set in progress, the favorites, then the rest by date. Sets
    of 10 tracks or more show; named, starred and live ones show at any length.
    What the user typed follows a set whose first plays are synced late.
  - The export of a set is read first (`GET …/performances/{id}/export-playlist`)
    and sent back whole to be written (`POST`, `{plan}`). Any other plan is
    refused with `stale_snapshot`. Order and repeats are those of the set. A lost
    file replaced by a Spotify stream has its `spotify_track_id` in the plan.
    `GET …?written={playlist}` answers `{written}`: whether the playlist of a plan
    whose answer was lost is in the folder.
  - Covers come only from the image hosts of Spotify and Deezer. Disconnecting
    Spotify clears its cover addresses and its links kept by the interface.
    This includes followed sources and saved import previews even when an
    interrupted write requires keeping the underlying records.
    Missing covers are filled in the background at startup, once Spotify is
    connected, after an import or a restore, and after a sync if the last run was
    cut short. Only `cover_url` changes. The worker waits one second before
    each Spotify request, including subsequent playlist pages. It fetches
    the remaining covers in [batches of up to 100 tracks](https://developer.spotify.com/personal/documentation/web-api/reference/get-several-tracks).
    Only HTTP 400 or 404 triggers individual fallback reads for a rejected batch.
    A rate limit ends the run and preserves completed work.
    A played file shows the cover of the event
    or followed track it is linked to, even once that track was ignored or left its
    playlist, never that of a link still to be confirmed. A followed track matched
    by title only loses its cover in the history once it leaves its playlist: its
    row no longer says whether the link was confirmed.
  - Library and event reviews echo the opaque `review_identity` of each track.
    It covers the requested metadata and, for linked tracks, the Rekordbox
    UUID, path and recording metadata. Linked and staged files are identified
    by device, inode, size and timestamps. The engine checks these before
    backup and again before tagging. A replacement during preparation rolls
    back the write and can leave a completed backup.
  - The event review covers every matched or ready row, including those
    hidden by search or filters. The UI sends the event name, tag, creation
    time and the ordered row IDs, states, content IDs, identities and staging paths in
    `review`. Both apply routes compare that snapshot under the write lock.
    A mismatch or a missing `review` returns `stale_snapshot` before applying.
    An event apply is all or nothing: a reviewed track whose file or recording
    is gone returns to missing and the whole plan is refused. A new plan needs
    a new agreement. Without its drive or database, neither a send, a search
    nor a pick-up of files takes a track for missing, and the collection is
    read again when the drive is back.
  - The library review sends `review.tracks`: the ID, state, content ID, staging
    path, identity, tags and missing tags of each track (`POST /api/library/apply`). A
    malformed or empty review is `invalid_request`; any difference returns
    `stale_snapshot` before a backup. Unlike an event, a track whose file or
    link is gone leaves the write: the others are written, and it is returned in
    `reclassified_missing`. Without the drive or database, nothing changes. A
    collection that cannot be read is its own error, never a stale plan.
  - A library tag that looks wrong is held back by the interface alone: the
    engine writes any reviewed plan. The question stays until it is answered.
    While most of a playlist cannot be read, the downloaded files whose tag nothing
    vouches for wait too. The answers are local to the Mac.
  - An interrupted write is named in a banner, its tracks are marked as to be
    checked, and the same diagnosis opens from the banner and the settings. An
    engine that stops answering during a send never counts as a success or a
    failure: once back, it says how the send ended.
  - Reading a playlist again returns each change (`added`, `updated` with the
    previous name, `returned`, `removed`) and how many refused tracks stay out.
    The list shows them until the next reading or the end of the session. A
    playlist track taken out by the user is `ignored` or `removed`, never
    imported again.
  - A removal is reviewed by fate. It never deletes an entry or a file that
    another event or the library counts on: `used_elsewhere` blocks it, like
    another My Tag. A playlist of the user counts too (`in_playlists`). A full
    deletion moves such a file to the Collection folder, except one that another
    event is about to send without an entry: that blocks it. A track set aside
    elsewhere counts on nothing.
  - A removal is journaled like a send (kind `removal`). Its files go to the
    trash after the commit. One that writes nothing to Rekordbox has no journal:
    its files go first, and a cut leaves its tracks in the list.
  - A deletion cut before its commit is always planned again, never replayed
    (`resume: retry`). One cut after only has its cleanup left
    (`resume: cleanup`): `left.trash` goes, `left.keep` stays in the folder, each
    file with its `reason` (`added`, `changed`, `used`, `copy_missing`). The
    plan is refused if that has changed at the time to confirm. Opening the
    preview never erases the trace of a write that may have begun.
  - While its deletion is unfinished, an event accepts nothing else: every write
    route answers `event_deletion_unfinished`. Without the drive, a deletion, a
    removal or a cleanup answers `storage_unavailable` and changes nothing.
  - The engine answers this Mac only: a foreign `Host` or `Origin` gets 403.
  - The active event is matched first, the others once in the background, as
    soon as Rekordbox is closed and the drive is there.
  - *A refusal says why and what to do.* Everything can be prepared while
    Rekordbox runs; the button that writes says that it waits for it to close.
  - *One first page* asks for the two folders and, optionally, for Spotify. It
    speaks the language of the system.
  - A backup is `unchecked`, `verified`, `invalid`, `newer` or `unavailable`
    (no manifest). The list (`GET /api/doctor/backups`) never reads in full, and
    is `storage_unavailable` without the drive rather than empty.
    `GET …/{name}/check` verifies every hash, then counts both databases, `now`
    and `then`, on temporary copies, and how many tracks `changed`. Each local
    track counts once, including additions and removals. The comparison covers
    metadata and linked names, tags, cue and loop details, and every position
    in each playlist. It ignores deleted rows and sync counters. The files that
    macOS leaves (`.DS_Store`, `._*`) are never part of a backup. `live` says that
    Rekordbox already holds that very state, and `state` names the present one. A
    disk that stops answering is `backup_unreadable`, never a verdict. A verdict lasts until the engine stops, and a fresh look that finds
    damage wins. The interface offers a restore only after that check, and never
    for a copy without a manifest or without the Syncbox database. The restore
    makes every check again and needs the music folder.
  - Once a restore succeeds, including one confirmed by a later check, the
    four collection screens discard their previous reports and selections.
    Settings keeps the confirmation visible. Download results are read from
    the restored queue, and late answers from the previous queue are ignored.
  - A lost answer to a restore is settled by `live`: both databases are replaced
    together or neither is. When Rekordbox was in that state already, or when
    `state` is not the one of before either, the interface says that it cannot
    tell. A restore and an import keep the two folders chosen on this computer.
  - A complete import is read first (`POST /api/data/inspect`, `{now, then, sha256}`).
    The counts and digest refer to one private copy. `POST /api/data/import`
    takes `{path, sha256}` and compares the digest of the staged export before
    migration with the one from inspection. A missing or different digest
    requires a fresh comparison. A pending link journal under the write lock
    stops replacement. A successful import keeps the previous data in a file
    that the interface shows.
  - The keyboard reaches everything: ⌘1 to ⌘4 for the places, ⌘, for the
    settings, Escape closes what is open. Each list on the left is one Tab stop,
    on the open item; the arrows, Home and End move, Return opens.
- **§10.10 — Configurable matching.** Removed. The constants of §5.3 are the
  contract. When Syncbox is not sure it asks, with the close recordings side by
  side, and it remembers the answer.


---

## 10. Appendices

- **Current implementation and test authority**: PROMPT-05, the Phase 1 report, and the phase handoffs (all archived in git history), plus the executable POCs indexed by [docs/POC-EVIDENCE.md](POC-EVIDENCE.md).
- **Material official and upstream sources**: recorded with URLs and access dates in the phase handoffs and final release closure (archived in git history). Historical `_research` and `_analysis` paths referenced by older prompts are not present in the current workspace and are not release inputs.
- **Release closure**: every applicable macOS v1 gate, including GitHub publication and public download-back, is closed for 0.2.2. Windows packaging and any evidence that could justify A2 belong to v2.
