import { createPinia, setActivePinia } from 'pinia'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'

import { api, setMutationBlockedHook } from '../../api/client'
import { DOWN_AFTER_FAILURES, OPEN_POLL_INTERVAL_MS, RETRY_DELAY_MS, useStatusStore } from '../status'

beforeEach(() => {
  setActivePinia(createPinia())
  vi.useFakeTimers() // hold the fast-retry timers so refresh() calls are ours
})
afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

test('startup grace: backend-down only after sustained failures, and one success resets', async () => {
  // sidecar not listening yet (app boot): fetch rejects → NetworkError
  vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('refused')))
  const status = useStatusStore()

  await status.refresh()
  expect(status.backendDown).toBe(false) // never on the FIRST failure

  for (let i = 1; i < DOWN_AFTER_FAILURES; i += 1) await status.refresh()
  expect(status.backendDown).toBe(true) // sustained → overlay
  expect(status.backendDownReason).toBe('unreachable')

  // the sidecar comes up: one success clears everything
  vi.stubGlobal(
    'fetch',
    vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ rb_open: false, spotify_connected: true })),
    ),
  )
  await status.refresh()
  expect(status.backendDown).toBe(false)
  expect(status.backendDownReason).toBeNull()
  expect(status.failures).toBe(0)
  expect(status.spotifyConnected).toBe(true)
  expect(status.spotifyAuthorizationPending).toBe(false)
  expect(status.spotifyAuthorizationResult).toBeNull()
})

test('several failures at once leave one retry, so the startup window keeps its length', async () => {
  const fetch = vi.fn().mockRejectedValue(new TypeError('refused'))
  vi.stubGlobal('fetch', fetch)
  const status = useStatusStore()
  // boot, the window coming to the front, a dialog that asks
  await Promise.all([status.refresh(), status.refresh(), status.refresh()])
  for (let retries = 1; retries <= 3; retries += 1) {
    await vi.advanceTimersByTimeAsync(RETRY_DELAY_MS)
    expect(fetch).toHaveBeenCalledTimes(3 + retries)
  }
  expect(status.backendDown).toBe(false)
})

test('shell lifecycle reason is preserved for the backend-down overlay', () => {
  const status = useStatusStore()
  status.setBackendDown(true, 'port_collision')
  expect(status.backendDown).toBe(true)
  expect(status.backendDownReason).toBe('port_collision')
  status.setBackendDown(false)
  expect(status.backendDownReason).toBeNull()
})

test('an answer that comes late never replaces a later one', async () => {
  const answers: Array<(body: object) => void> = []
  vi.stubGlobal('fetch', () => new Promise((resolve) => answers.push((body) => resolve(Response.json(body)))))
  const status = useStatusStore()
  const both = [status.refresh(), status.refresh()]
  answers[1]({ rb_open: false })
  await both[1]
  answers[0]({ rb_open: false, link_recovery_pending: true })
  await both[0]
  expect(status.recoveryPending).toBe(false)
})

test('a refusal because of an interrupted write pauses the writes at once', async () => {
  vi.stubGlobal('fetch', () => new Promise(() => {})) // no status yet
  const status = useStatusStore()
  status.start()
  vi.stubGlobal('fetch', async (url: string) =>
    url.endsWith('/status') ? new Promise(() => {}) : Response.json({ error: 'link_recovery_required', message: 'x' }, { status: 409 }))
  await expect(api.post('/api/library/apply')).rejects.toThrow()
  expect(status.recoveryPending).toBe(true)
  setMutationBlockedHook(null)
})

test('the buttons come back seconds after Rekordbox quits, without a poll while it is closed', async () => {
  let rb_open = true
  const fetch = vi.fn(async () => Response.json({ rb_open }))
  vi.stubGlobal('fetch', fetch)
  const status = useStatusStore()
  status.start()
  await vi.advanceTimersByTimeAsync(0)
  expect(status.rbOpen).toBe(true)
  rb_open = false
  await vi.advanceTimersByTimeAsync(OPEN_POLL_INTERVAL_MS)
  expect(status.rbOpen).toBe(false)
  const asked = fetch.mock.calls.length
  await vi.advanceTimersByTimeAsync(2 * OPEN_POLL_INTERVAL_MS)
  expect(fetch).toHaveBeenCalledTimes(asked)
  setMutationBlockedHook(null)
})

test('an outcome recorded without its time is told too, until it is read', () => {
  const status = useStatusStore()
  status.acknowledge() // a send, with no outcome to read
  expect(status.read).toBeUndefined()
  status.recovery = { at: null } as never
  status.acknowledge()
  expect(status.read).toBeNull()
})
