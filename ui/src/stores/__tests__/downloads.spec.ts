/* The queue lives in the engine: opening the app in the middle of a batch must
   show where it is, and a batch must be handed over whole. */

import { createPinia, setActivePinia } from 'pinia'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'

import { stubEngine } from '../../__tests__/engine'
import { setConsentBroker } from '../../api/client'
import { POLL_MS, useDownloadsStore } from '../downloads'

beforeEach(() => setActivePinia(createPinia()))
afterEach(() => {
  vi.unstubAllGlobals()
  vi.useRealTimers()
  setConsentBroker(null)
})

const BATCH = 'POST /api/acquisition/jobs/batch'
const job = (id: number, status: string, more = {}) => ({
  id,
  scope: 'event',
  ref: String(id),
  event_track_id: id,
  status,
  ...more,
})

test('opening the app shows the last results and follows what still runs', async () => {
  vi.useFakeTimers()
  let reads = 0
  stubEngine({
    'GET /api/acquisition/jobs': () => {
      reads += 1
      const running = reads < 3
      return {
        active: running ? [job(3, 'running')] : [],
        recent: [
          ...(running ? [] : [job(3, 'downloaded', { quality: 1 })]),
          job(2, 'failed', { error: 'boom' }),
        ],
      }
    },
  })
  const downloads = useDownloadsStore()
  const resumed = downloads.resume()
  await vi.advanceTimersByTimeAsync(0)
  expect(downloads.states).toEqual({
    'event:2': { phase: 'failed', error: 'boom' },
    'event:3': { phase: 'running' },
  })
  expect(downloads.total).toBe(1)

  await vi.advanceTimersByTimeAsync(POLL_MS * 2)
  await resumed
  expect(downloads.states['event:3']).toEqual({ phase: 'downloaded', quality: 1 })
  expect(downloads.running).toBe(false)
  expect(downloads.finished).toBe(1) // what tells the open list to reload
})

test('forty downloads are followed with one request at a time, not forty', async () => {
  vi.useFakeTimers()
  const ids = Array.from({ length: 40 }, (_, i) => i + 1)
  let done = false
  const calls = stubEngine({
    [BATCH]: { jobs: ids.map((id) => job(id, 'queued')) },
    'GET /api/acquisition/jobs': () => ({
      active: done ? [] : ids.map((id) => job(id, 'queued')),
      recent: done ? ids.map((id) => job(id, 'downloaded')) : [],
    }),
  })
  const running = useDownloadsStore().run(ids.map((id) => ({ scope: 'event', row_id: id })))
  await vi.advanceTimersByTimeAsync(POLL_MS * 4)
  expect(calls).toHaveLength(1 + 4)
  done = true
  await vi.advanceTimersByTimeAsync(POLL_MS)
  expect(await running).toEqual({ ok: 40, failed: 0 })
})

test('a batch is one request, and each result goes to its own track', async () => {
  const calls = stubEngine({
    // answered in another order than asked
    [BATCH]: { jobs: [job(2, 'failed', { error: 'no isrc' }), job(1, 'downloaded', { quality: 1 })] },
  })
  const downloads = useDownloadsStore()
  const items = [
    { scope: 'event' as const, row_id: 1 },
    { scope: 'event' as const, row_id: 2 },
  ]
  expect(await downloads.run(items)).toEqual({ ok: 1, failed: 1 })
  expect(calls).toMatchObject([{ body: { items } }])
  expect(downloads.states).toEqual({
    'event:1': { phase: 'downloaded', quality: 1 },
    'event:2': { phase: 'failed', error: 'no isrc' },
  })
})

test('an answer that forgets a track is a failure, not a success counted twice', async () => {
  stubEngine({ [BATCH]: { jobs: [job(1, 'downloaded'), job(1, 'downloaded')] } })
  const downloads = useDownloadsStore()
  expect(
    await downloads.run([
      { scope: 'event', row_id: 1 },
      { scope: 'event', row_id: 2 },
    ]),
  ).toEqual({ ok: 0, failed: 2 })
  expect(downloads.states['event:2'].phase).toBe('failed')
})

test('replacing files of the collection asks once for the batch, and no means no', async () => {
  const calls = stubEngine({
    [BATCH]: (body) => ({
      jobs: body.items.map((item: { content_id: string }) => ({
        id: Number(item.content_id),
        scope: 'collection',
        ref: item.content_id,
        status: 'downloaded',
      })),
    }),
  })
  const items = ['7', '8'].map((content_id) => ({
    scope: 'collection' as const,
    content_id,
    relink: true,
  }))
  const ask = vi.fn().mockResolvedValueOnce(false).mockResolvedValueOnce(true)
  setConsentBroker(ask)
  const downloads = useDownloadsStore()

  expect(await downloads.run(items)).toEqual({ ok: 0, failed: 0 })
  expect(calls).toEqual([])
  expect(await downloads.run(items)).toEqual({ ok: 2, failed: 0 })
  expect(calls[0].body.items).toEqual(items.map((item) => ({ ...item, anlz_consent: true })))
  expect(ask).toHaveBeenCalledTimes(2)
})

test('a failed reading is asked again; a job the engine forgot is not waited for', async () => {
  vi.useFakeTimers()
  let reads = 0
  stubEngine({
    [BATCH]: { jobs: [job(1, 'queued'), job(2, 'queued')] },
    'GET /api/acquisition/jobs': () => {
      reads += 1
      if (reads === 1) throw new TypeError('refused') // the engine restarts
      return { active: [], recent: [job(1, 'downloaded')] }
    },
  })
  const downloads = useDownloadsStore()
  const running = downloads.run([
    { scope: 'event', row_id: 1 },
    { scope: 'event', row_id: 2 },
  ])
  await vi.advanceTimersByTimeAsync(POLL_MS)
  expect(downloads.states['event:1'].phase).toBe('queued')
  await vi.advanceTimersByTimeAsync(POLL_MS)
  expect(await running).toEqual({ ok: 1, failed: 1 })
  expect(downloads.states).toEqual({ 'event:1': { phase: 'downloaded' } })
  expect(downloads.running).toBe(false)
})
