/* ONE API client for the whole app: it types the engine's error envelope and
   centralizes three answers. 423 tells the status store that Rekordbox is
   open, 428 asks the user for consent and calls once more with it, and a
   failed connection is a NetworkError, so that "down" and "refused" differ. */

import type { PlaylistSyncResult } from './types'

export const BASE_URL = 'http://127.0.0.1:8766'

export type ApiErrorCode =
  | 'mutation_blocked'
  | 'stale_snapshot'
  | 'conflict'
  | 'event_name_taken'
  | 'link_recovery_required'
  | 'missing_tags'
  | 'consent_required'
  | 'spotify_not_connected'
  | 'spotify_api_error'
  | 'provider_unreachable'
  | 'internal_error'
  | 'oauth_callback_port_in_use'
  | 'not_found'
  | 'invalid_request'

export interface ApiErrorBody extends Partial<PlaylistSyncResult> {
  error: ApiErrorCode
  message: string
  message_key?: string
  /** stale_snapshot: the sidecar guarantees nothing was written, no backup */
  action?: 'rerun_dry_run'
  consent?: 'anlz' | 'permanent_delete'
  /** missing_tags: their names, as one text */
  tags?: string
  path?: string
  /** spotify_api_error: the upstream Spotify status (404 = private playlist) */
  status_code?: number
  /** spotify_api_error: QUOTA_EXCEEDED concerns every request, not one playlist */
  error_code?: string
}

export class ApiError extends Error {
  constructor(
    public readonly status: number,
    public readonly body: ApiErrorBody,
  ) {
    super(body.message)
    this.name = 'ApiError'
  }

  get code(): ApiErrorCode {
    return this.body.error
  }
}

/** The engine does not answer (connection refused, or it is restarting). */
export class NetworkError extends Error {
  constructor(cause: unknown) {
    super('sidecar unreachable')
    this.name = 'NetworkError'
    this.cause = cause
  }
}

/** ConsentHost registers itself here: it asks the user, and resolves true
    when they agree. Consent is never remembered, it covers ONE more call. */
export type ConsentBroker = (body: ApiErrorBody) => Promise<boolean>
let consentBroker: ConsentBroker | null = null
export function setConsentBroker(broker: ConsentBroker | null): void {
  consentBroker = broker
}

/** The same question asked beforehand, once for a whole batch of downloads
    instead of once per file. */
export async function requestConsent(kind: 'anlz' | 'permanent_delete'): Promise<boolean> {
  if (!consentBroker) return false
  return consentBroker({ error: 'consent_required', message: '', consent: kind } as ApiErrorBody)
}

const CONSENT_FLAG: Record<'anlz' | 'permanent_delete', string> = {
  anlz: 'anlz_consent',
  permanent_delete: 'consent_to_permanent_delete',
}

/** the status store registers itself here: Rekordbox is open, or a write that
    was cut short has to be checked first */
let mutationBlockedHook: ((code: ApiErrorCode) => void) | null = null
export function setMutationBlockedHook(hook: ((code: ApiErrorCode) => void) | null): void {
  mutationBlockedHook = hook
}

async function doFetch<T>(method: string, path: string, body?: unknown): Promise<T> {
  let response: Response
  try {
    response = await fetch(`${BASE_URL}${path}`, {
      method,
      // The WebKit HTTP cache outlives a sidecar process and even local app
      // copies sharing the bundle identifier. Loopback state and OAuth URLs
      // must always come from the currently supervised sidecar.
      cache: 'no-store',
      headers: body === undefined ? undefined : { 'content-type': 'application/json' },
      body: body === undefined ? undefined : JSON.stringify(body),
    })
  } catch (cause) {
    throw new NetworkError(cause)
  }
  if (response.ok) {
    return (await response.json()) as T
  }
  const errorBody = (await response.json().catch(() => ({
    error: 'invalid_request' as const,
    message: `HTTP ${response.status}`,
  }))) as ApiErrorBody
  if (response.status === 423 || errorBody.error === 'link_recovery_required') {
    mutationBlockedHook?.(errorBody.error)
  }
  throw new ApiError(response.status, errorBody)
}

async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
  try {
    return await doFetch<T>(method, path, body)
  } catch (error) {
    // A duplicate merge never authorizes file deletion, even on a legacy 428.
    if (path === '/api/duplicates/resolve') throw error
    if (error instanceof ApiError && error.status === 428 && error.body.consent && consentBroker) {
      if (await consentBroker(error.body)) {
        const flag = CONSENT_FLAG[error.body.consent]
        return await doFetch<T>(method, path, { ...(body as object), [flag]: true })
      }
    }
    throw error
  }
}

export const api = {
  get: <T>(path: string) => request<T>('GET', path),
  post: <T>(path: string, body?: unknown) => request<T>('POST', path, body ?? {}),
  put: <T>(path: string, body: unknown) => request<T>('PUT', path, body),
  patch: <T>(path: string, body: unknown) => request<T>('PATCH', path, body),
  delete: <T>(path: string) => request<T>('DELETE', path),
}
