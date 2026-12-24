/* What the engine says of the outside world: is Rekordbox open, is Spotify
   connected. Read every 30 s, every 5 s while Rekordbox is open (its buttons
   wait for it to quit), when the window comes back to the front, and after any
   refusal because Rekordbox is open. Every button that writes to
   Rekordbox reads it here. */

import { defineStore } from 'pinia'

import { NetworkError, api, setMutationBlockedHook } from '../api/client'
import { onBackendDown } from '../shell'

interface StatusPayload {
  rb_open: boolean
  spotify_connected: boolean
  spotify_authorization_pending?: boolean
  spotify_authorization_result?: 'ok' | 'error' | 'expired' | null
  unavailable_paths?: UnavailablePath[]
  link_recovery_pending?: boolean
  link_recovery?: Recovery
}
/** A write to Rekordbox that was cut short: not checked yet, impossible to
    prove, or settled since the engine started. */
export interface Recovery {
  state: 'pending' | 'blocked' | 'repaired' | 'uncommitted' | 'accepted'
  /** blocked: why its outcome cannot be proven */
  reason: string | null
  kind: 'event' | 'library' | 'duplicate' | 'removal' | null
  at: string | null
  event_id: number | null
  name: string | null
  /** how many; `titles` names the first ones */
  tracks: number
  track_ids: number[]
  titles: Array<string | null>
  /** accepted: how many tracks the user recognized, and left as they were */
  kept?: number
  left?: number
}
/** A folder or a file the settings name, that is not there any more. */
export type UnavailablePath = 'storage_root' | 'rekordbox_db_path'

export const POLL_INTERVAL_MS = 30_000
export const OPEN_POLL_INTERVAL_MS = 5_000
/** The frozen sidecar measured 8.2 s on its first cold start. Quick retries
    give it a 12 s startup window; the shell event still reports exhausted
    restarts immediately. */
export const DOWN_AFTER_FAILURES = 15
export const RETRY_DELAY_MS = 800

let asked = 0
let answered = 0
/** one for the app: failures that overlap must not each start their own */
let retry: ReturnType<typeof setTimeout> | undefined

export const useStatusStore = defineStore('status', {
  state: () => ({
    rbOpen: false,
    spotifyConnected: false,
    spotifyAuthorizationPending: false,
    spotifyAuthorizationResult: null as 'ok' | 'error' | 'expired' | null,
    unavailablePaths: [] as UnavailablePath[],
    recoveryPending: false,
    recovery: null as Recovery | null,
    /** its dialog is open */
    diagnosing: false,
    /** the outcome the user has read, by its time: null for one that was
        recorded without it, undefined for none */
    read: undefined as string | null | undefined,
    /** true once the supervisor exhausted its restarts (shell event) or the
        sidecar stops answering; the backend-down overlay reads this */
    backendDown: false,
    backendDownReason: null as string | null,
    loaded: false,
    failures: 0,
  }),
  actions: {
    async refresh() {
      const request = ++asked
      try {
        const status = await api.get<StatusPayload>('/api/status')
        if (request < answered) return // a later question was answered first
        answered = request
        this.rbOpen = status.rb_open
        this.spotifyConnected = status.spotify_connected
        this.spotifyAuthorizationPending = Boolean(status.spotify_authorization_pending)
        this.spotifyAuthorizationResult = status.spotify_authorization_result ?? null
        this.unavailablePaths = status.unavailable_paths ?? []
        this.recoveryPending = Boolean(status.link_recovery_pending)
        this.recovery = status.link_recovery ?? null
        this.backendDown = false
        this.backendDownReason = null
        this.failures = 0
        this.loaded = true
      } catch (error) {
        if (error instanceof NetworkError) {
          this.failures += 1
          if (this.failures >= DOWN_AFTER_FAILURES) {
            this.backendDown = true
            this.backendDownReason = 'unreachable'
          }
          // fast retry during the grace window (startup boot, blips)
          else {
            clearTimeout(retry)
            retry = setTimeout(() => void this.refresh(), RETRY_DELAY_MS)
          }
        }
        /* ApiError: sidecar alive but unhappy — keep the last known status */
      }
    },
    /** Look at how the interrupted write ended. It reads Rekordbox, repairs the
        links of Syncbox when the outcome is proven, and sends nothing. */
    async verify() {
      await api.post('/api/doctor/links/recover')
      await this.refresh()
    },
    /** The outcome was read, or a later write to Rekordbox made it old news. */
    acknowledge() {
      if (this.recovery) this.read = this.recovery.at
    },
    /** Wire the poll loop + focus + 423 interceptor. Call once at app boot. */
    start() {
      setMutationBlockedHook((code) => {
        // immediate, then confirm
        if (code === 'link_recovery_required') this.recoveryPending = true
        else this.rbOpen = true
        void this.refresh()
      })
      onBackendDown((reason) => this.setBackendDown(true, reason))
      window.addEventListener('focus', () => void this.refresh())
      setInterval(() => void this.refresh(), POLL_INTERVAL_MS)
      setInterval(() => {
        if (this.rbOpen) void this.refresh()
      }, OPEN_POLL_INTERVAL_MS)
      void this.refresh()
    },
    setBackendDown(down: boolean, reason: string | null = null) {
      this.backendDown = down
      this.backendDownReason = down ? reason : null
    },
  },
})
