/* Shared payload shapes of the sidecar REST contract (api.py). Only the
   fields the UI actually reads — the sidecar may send more. */

export interface Source {
  id: number
  spotify_playlist_id: string
  name: string
  snapshot_id: string | null
  tags: string[]
  enabled: number
  status: string
  created_at: string
  cover_url: string | null
  last_synced_at: string | null
}

export interface PlaylistSyncResult {
  results: Array<{
    source_id: number
    outcome: 'changed' | 'unchanged' | 'failed' | 'not_attempted'
    error?: string
    error_code?: string
  }>
  summary: {
    status: 'completed' | 'partial' | 'failed'
    total: number
    synced: number
    changed: number
    unchanged: number
    failed: number
    not_attempted: number
  }
}

export interface ReviewedTrack {
  id: number
  status: string
  content_id: string | null
  staging_file_path: string | null
  /** Opaque identity of the recording and file at the time the list was read. */
  review_identity: string | null
}

export interface LibraryTrack extends ReviewedTrack {
  source_id: number
  spotify_track_id: string
  title: string | null
  artist: string | null
  duration_ms: number | null
  isrc: string | null
  cover_url?: string | null
  matched_version?: Pick<MatchCandidate, 'title' | 'artist' | 'duration_ms'> | null
  match_method: string | null
  confidence: number | null
  tags: string[]
  prior_status: string | null
  /** Only a checked link can confirm that no tag is missing. */
  tag_status: 'checked' | 'unavailable' | 'missing_link' | 'not_applicable'
  missing_tags: string[]
  /** what its Rekordbox entry carries, whoever put it there */
  current_tags: string[]
}

export interface MyTag {
  name: string
  category: string | null
}

export interface PlaylistPreview {
  name: string
  owner: string | null
  tracks_total: number
  image_url: string | null
}

export interface SpotifyPlaylist extends PlaylistPreview {
  spotify_playlist_id: string
}

export interface EventSummary {
  id: number
  name: string
  slug: string
  default_tag: string
  spotify_playlist_id: string
  staging_dir: string | null
  status: string
  applied_at: string | null
  created_at: string
  /** the day of the gig, 'YYYY-MM-DD'; null as long as nobody gave it */
  held_on: string | null
  pinned: number
  /** set once its deletion started: it can only be finished */
  delete_phase?: string | null
  /** how many tracks in each status */
  counts: Record<string, number>
}

export interface EventTrack extends ReviewedTrack {
  event_id: number
  spotify_track_id: string | null
  source_provider?: 'spotify' | 'deezer' | 'youtube' | 'soundcloud' | null
  source_item_id?: string | null
  source_url?: string | null
  source_import_id?: string | null
  source_position?: number | null
  acquisition?: { provider: string; available: boolean; reason: string | null }
  title: string | null
  artist: string | null
  duration_ms: number | null
  isrc: string | null
  /** artwork at Spotify or Deezer, when the source gives one */
  cover_url?: string | null
  confidence: number | null
  added_after_apply: number
  prior_status: string | null
  /** Where the row came from. Only `playlist` rows take part in a refresh's
      diff, so only they can be signalled as having left the playlist. */
  origin: 'playlist' | 'manual' | 'adopted'
  /** §5.7 adoption: the row was created from an audio file the user dropped
      in the event's staging folder, not from Spotify nor typed by hand.
      Exactly `origin === 'adopted'` — kept because it reads better at every
      call site than the three-way comparison. */
  adopted: boolean
  /** Adopted + `matched`: the dropped file duplicates a title already in the
      collection — apply tags the existing entry instead of importing a copy. */
  duplicates_collection: boolean
  /** The duplicated collection entry, when the snapshot could be read. Both
      are null when it could not — a normal state, not an error, so the
      notice falls back to its generic wording. */
  duplicate_title: string | null
  duplicate_artist: string | null
  /** Set once the user picked the version; an automatic match leaves it empty. */
  chosen_content_id?: string | null
  /** The linked collection entry can differ from the original request. */
  matched_version?: Pick<MatchCandidate, 'title' | 'artist' | 'duration_ms'> | null
}

export interface LinkImportEntry {
  entry_key: string
  position: number
  provider: string
  item_id: string | null
  url: string | null
  title: string | null
  artist: string | null
  available: boolean
  existing_status?: string | null
  repeated?: boolean
}

export interface EventLinkImport {
  id: string
  event_id: number
  state: 'queued' | 'resolving' | 'ready' | 'failed' | 'committed' | 'dismissed'
  source_provider: string
  canonical_url: string
  error: string | null
  manifest: { title: string; resource_type: string; entries: LinkImportEntry[] } | null
  result: { added: number; outcomes: { entry_key: string; outcome: string; event_track_id: number | null }[] } | null
}

export type FileOwnership = 'app_managed' | 'permanent_library' | 'external'

export type EventDeleteTrackAction =
  'already_permanent' | 'migrate_to_collection' | 'delete_with_event' | 'keep_in_place'

export interface EventDeleteTrackPlan {
  content_id: string
  title: string | null
  artist: string | null
  source_path: string | null
  ownership: FileOwnership
  retaining_mytags: string[]
  /** other events and playlists that count on it, sent there or not */
  used_by?: string[]
  /** the playlists of the user it is in, in Rekordbox */
  playlists?: string[]
  action: EventDeleteTrackAction
  destination_path: string | null
  anlz_update_required: boolean
}

export interface EventDeletePreview {
  dry_run: boolean
  plan_version: number
  event_id: number
  event_name: string
  fingerprint: Fingerprint
  /** false when the event was never sent: nothing to write there, nor back up */
  needs_rekordbox: boolean
  tag_id: string | null
  tracks: EventDeleteTrackPlan[]
  playlists: Array<{ playlist_id: string; name: string }>
  xml_artifacts: string[]
  staging_artifacts: string[]
  expected_file_deletions: string[]
  unresolved?: EventDeleteIssue[]
  /** an interrupted deletion: Rekordbox has it and the folder is left, or
      nothing was written yet */
  resume?: 'cleanup' | 'retry'
  /** cleanup: what goes to the trash now, and what stays in the folder */
  left?: { trash: string[]; keep: EventFileKept[] }
  validation: unknown
}

export interface EventFileKept {
  path: string
  reason: 'added' | 'changed' | 'used' | 'copy_missing'
  used_by: string[]
}

/** A file of the event folder that nothing uses, and what tells it from another
    put at the same place since. */
export interface UnlistedFile {
  path: string
  mark: string
}

export interface EventDeleteIssue {
  id: string
  kind: string
  title: string | null
  artist: string | null
  job_id?: number
  status?: string
  used_by?: string[]
  resolution_options: string[]
}

/** add-event-track-removal: the preview plan for a batch removal. Only
    `needs_rekordbox`, `tracks` and `unresolved` are read — every other field
    (validation, fingerprint, plan_version) is opaque and echoed VERBATIM. */
export interface EventTrackRemovalPlan {
  plan_version: number
  event_id: number
  /** false when every batch entry was never applied — no Rekordbox write, so
      no closed-Rekordbox guard for that batch. */
  needs_rekordbox: boolean
  tracks: EventRemovalTrackPlan[]
  /** the Rekordbox entries that lose the tag of the event */
  entries: Array<{ content_id: string; soft_delete: boolean }>
  expected_file_deletions: string[]
  unresolved?: EventRemovalIssue[]
  validation?: unknown
  fingerprint?: Fingerprint
}

export type EventRemovalAction =
  | 'already_permanent'
  | 'keep_in_place'
  | 'delete_with_event'
  | 'never_applied'

export interface EventRemovalTrackPlan {
  track_id: number
  content_id: string | null
  title: string | null
  artist: string | null
  action: EventRemovalAction
  source_path: string | null
  file_deleted: boolean
  /** Its Rekordbox entry or its staged file is still used by a track staying in
      the event, by another event or by the library: that one stays. */
  shared_with_kept_track?: boolean
  /** the other events and playlists that keep its file */
  used_by?: string[]
}

export interface EventRemovalIssue {
  id: string
  kind: string
  title: string | null
  artist: string | null
  content_id: string | null
  retaining_mytags?: string[]
  playlists?: string[]
  used_by?: string[]
  resolution_options: string[]
}

/** What reading the playlist again changed, row by row. */
export interface PlaylistChange {
  track_id: number
  kind: 'added' | 'updated' | 'returned' | 'removed'
  was: { title: string | null; artist: string | null } | null
}
export interface PlaylistRefresh {
  added: number
  updated: number
  removed: number
  changes: PlaylistChange[]
  /** in the playlist, but refused or taken out by the user: they stay out */
  set_aside: number
}

export interface MatchCandidate {
  content_id: string
  file_path?: string | null
  same_title_artist?: boolean
  title: string | null
  artist: string | null
  duration_ms: number | null
  bit_rate: number | null
  confidence: number
  format?: string
  /** null = Rekordbox does not say */
  analysed?: boolean | null
}

/** What was checked just now about one track; null = could not be. */
export interface TrackFacts {
  file: boolean | null
  /** false = it was linked to an entry that Rekordbox no longer has */
  entry: boolean | null
  analysed: boolean | null
  /** its entry carries the tag of the event */
  tagged: boolean | null
  version: Pick<MatchCandidate, 'title' | 'artist' | 'duration_ms'> | null
}

/** mutate() freshness fingerprint — echoed back VERBATIM (JSON arrays). */
export type Fingerprint = unknown

/** Why nothing can be said of a file that is not found: it is not lost, and
    can be neither removed nor downloaded. The reason is also an `errors.*`. */
export interface Unreachable {
  reason: 'drive_unplugged' | 'storage_unavailable' | 'file_unreadable'
  /** of the drive, the folder or the file */
  name: string
}

/** How many tracks each check of the collection found. */
export interface CollectionSummary {
  tracks: number
  duplicates: number
  missing: number
  /** out of reach, see Unreachable: not missing */
  unreachable: number
  untagged: number
  metadata: number
}

export interface DuplicateMember {
  content_id: string
  title: string | null
  artist: string | null
  duration_ms: number | null
  bit_rate: number | null
  file_path: string | null
  file_missing: boolean
  play_count: number | null
  cue_count: number
  tags: string[]
  /** in the same order: two tags can have the same name */
  tag_ids: string[]
  /** where it is, in order: the same playlist can hold it twice */
  playlists?: Array<{ id: string; name: string; positions: number[] }>
  unreachable?: Unreachable | null
  /** the user chose another copy for a followed track or an event: this one
      cannot take its place */
  replaces_selection?: boolean
}

export interface DuplicateGroup {
  key: string
  /** Recording identity is uncertain even if the group shares an ISRC. */
  warning: boolean
  blocked_reason:
    | 'incompatible_metadata'
    | 'multiple_cued_tracks'
    | 'no_available_file'
    | 'cued_file_unavailable'
    | null
  members: DuplicateMember[]
  keeper: {
    content_id: string
    reason: 'file_present' | 'quality' | 'cues' | 'plays' | 'date' | 'content_id' | 'identical'
  }
}

export interface DuplicateList {
  groups: DuplicateGroup[]
  fingerprint: Fingerprint
}

export interface MissingEntry {
  scope: 'library' | 'event' | 'collection'
  /** library/event rows carry an app-DB int id; collection rows reuse content_id */
  id: number | string
  content_id?: string
  title: string | null
  artist: string | null
  spotify_track_id?: string | null
  source_provider?: 'spotify' | 'deezer' | 'youtube' | 'soundcloud' | null
  source_url?: string | null
  status?: string
  file_path?: string | null
  resolved_path?: string | null
  unreachable?: Unreachable | null
  purchase_links: Array<{ store: string; url: string }>
  relink_candidates: Array<{
    path: string
    score: number
    format: string
    duration_s?: number
  }>
  acquisition?: {
    provider: 'deezer' | 'youtube' | 'soundcloud'
    available: boolean
    reason?: string | null
  }
}

export interface DeezerSearchResult {
  id: number
  title: string | null
  artist: string | null
  album: string | null
  duration: number | null
  preview_url: string | null
  cover_url: string | null
}

export interface UntaggedTrack {
  content_id: string
  title: string | null
  artist: string | null
  category: 'junk' | 'dup_of_tagged' | 'alt_version' | 'review'
  unreachable?: Unreachable | null
}

export interface UntaggedList {
  tracks: UntaggedTrack[]
  fingerprint: Fingerprint
}

export interface TitleFix {
  content_id: string
  field: 'title' | 'artist' | 'remixer'
  before: string | null
  after: string
}

export interface TitleFixes {
  payload: TitleFix[]
  /** the tracks concerned, as they are now, by content id */
  tracks: Record<string, { title: string | null; artist: string | null }>
  fingerprint: Fingerprint
}

export interface PerformanceCut {
  ended: string
  resumed: string
}

export interface PerformanceSummary {
  id: number
  name: string | null
  hidden: number
  favorite: number
  /** the day the gig was really played, for the ones copied from a USB stick */
  played_on: string | null
  /** UTC 'YYYY-MM-DD HH:MM:SS' — render in local time */
  started_at: string
  ended_at: string
  track_count: number
  session_count: number
  cuts: PerformanceCut[]
  bulk_import: number
  /** only on the list payload */
  overlaps?: boolean
}

export interface PerformanceTrack {
  uuid: string
  content_id: string | null
  title: string | null
  artist: string | null
  spotify_track_id: string | null
  cover_url?: string | null
  played_at: string
  rb_history_name: string
}

export interface PerformanceDetail extends PerformanceSummary {
  tracks: PerformanceTrack[]
  /** the event most of whose tracks were played, when one stands out */
  event: { id: number; name: string; played: number; total: number } | null
}

/** What the export would write now. Sent back whole to confirm it: the engine
    refuses any other. */
export interface PerformanceExportPlan {
  folder: string
  playlist: string
  /** each play, in order. revive and stream: no file, a Spotify reference */
  tracks: Array<{
    uuid: string
    content_id: string | null
    action: 'keep' | 'revive' | 'stream' | 'missing'
    /** stream: what is written in place of the file */
    spotify_track_id?: string
  }>
}
export interface PerformanceExport {
  playlist: string
  folder: string
  tracks: number
}

export interface PerformanceLive {
  active: boolean
  performance: PerformanceSummary | null
  tracks: PerformanceTrack[]
}

export interface BackupInfo {
  name: string
  size_bytes: number
  /** what Syncbox was about to do */
  reason: string | null
  /** Both databases are present. This alone does not verify their contents. */
  coherent: boolean
  verification: 'unchecked' | 'verified' | 'invalid' | 'newer' | 'unavailable'
  verified: boolean
  pinned: boolean
}
/** How much a database holds. A number that could not be read is not there. */
export type Holdings = Partial<
  Record<'tracks' | 'playlists' | 'events' | 'sources' | 'performances', number>
>
/** A backup read in full. Without its proof, there is nothing to compare. */
export interface BackupCheck {
  verification: 'verified' | 'invalid' | 'newer'
  now?: Holdings
  then?: Holdings
  /** Rekordbox is already, byte for byte, as in this backup */
  live?: boolean
  /** the tracks that are not the same in both */
  changed?: number | null
  /** stands for the Rekordbox database as it is: another one, and it was written */
  state?: string
}

interface AddOn {
  installed: boolean
  /** bytes to download */
  size?: number
  /** why there is nothing to download */
  reason?: string
}
export interface DownloadServices {
  enabled: boolean
  has_arl: boolean
  component: AddOn
  web_audio: { enabled: boolean; component: AddOn }
}
