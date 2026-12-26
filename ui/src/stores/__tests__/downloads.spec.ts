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

test('what the engine no longer tells goes, and what it tells late changes nothing', async () => {
  let recent = [job(2, 'failed', { error: 'boom' }), job(1, 'downloaded')]
  stubEngine({ 'GET /api/acquisition/jobs': () => ({ active: [], recent }) })
  const downloads = useDownloadsStore()
  await downloads.resume()
  downloads.states['event:7'] = { phase: 'failed', error: 'never sent' }

  // its event was deleted, and its number went to a new track
  recent = [job(1, 'running')]
  await downloads.resume()
  expect(Object.keys(downloads.states)).toEqual(['event:1', 'event:7'])
  expect(downloads.states['event:1'].phase).toBe('downloaded') // an answer from before its end
  expect(Object.keys(downloads.jobs)).toEqual(['event:1'])
})

test('a late poll and a late submission cannot overwrite the restored queue', async () => {
  vi.useFakeTimers()
  let release = () => {}
  const pending = new Promise<void>((resolve) => { release = resolve })
  let restored = false
  const old = job(1, 'downloaded')
  const current = job(1, 'failed', { error: 'unavailable' })
  stubEngine({
    [BATCH]: async () => {
      await pending
      return { jobs: [job(2, 'downloaded')] }
    },
    'GET /api/acquisition/jobs': async () => {
      if (restored) return { recent: [current] }
      await pending
      return { recent: [old] }
    },
  })
  const downloads = useDownloadsStore()
  const poll = downloads.follow([job(1, 'queued')])
  const batch = downloads.run([{ scope: 'event', row_id: 2 }])
  const read = downloads.look()
  await vi.advanceTimersByTimeAsync(POLL_MS)
  expect(downloads.total).toBe(1)
  restored = true
  await downloads.afterRestore()
  release()
  await Promise.all([poll, batch, read])
  expect(downloads.jobs).toEqual({ 'event:1': current })
  expect(downloads.states).toEqual({ 'event:1': { phase: 'failed', error: 'unavailable' } })
  expect([downloads.finished, downloads.done, downloads.total]).toEqual([0, 0, 0])
})

test('a new attempt hides the old one, whatever the order they are told in', async () => {
  const again = job(5, 'downloaded', { event_track_id: 2 })
  stubEngine({ 'GET /api/acquisition/jobs': { active: [], recent: [again, job(2, 'failed')] } })
  const downloads = useDownloadsStore()
  await downloads.resume()
  expect(downloads.jobs['event:2'].id).toBe(5)
  expect(downloads.states['event:2'].phase).toBe('downloaded')
})

test('a download found on return is followed to its end, and once', async () => {
  vi.useFakeTimers()
  let done = false
  stubEngine({
    'GET /api/acquisition/jobs': () => ({
      active: done ? [] : [job(3, 'running')],
      recent: done ? [job(3, 'downloaded')] : [],
    }),
  })
  const downloads = useDownloadsStore()
  const both = Promise.all([downloads.resume().then(() => {}), vi.advanceTimersByTimeAsync(0).then(downloads.resume)])
  await vi.advanceTimersByTimeAsync(0)
  expect(downloads.total).toBe(1)
  done = true
  await vi.advanceTimersByTimeAsync(POLL_MS)
  await both
  expect(downloads.states['event:3'].phase).toBe('downloaded')
  expect(downloads.finished).toBe(1)
  expect(downloads.running).toBe(false)
})

test('the same job started again is not a late answer', async () => {
  vi.useFakeTimers()
  let told = job(4, 'relink_blocked', { updated_at: '2026-12-22 10:00:00' })
  stubEngine({
    'GET /api/acquisition/jobs': () =>
      told.status === 'running' ? { active: [told], recent: [] } : { active: [], recent: [told] },
  })
  const downloads = useDownloadsStore()
  await downloads.resume()
  told = job(4, 'running', { updated_at: '2026-12-22 10:05:00' })
  const again = downloads.resume()
  await vi.advanceTimersByTimeAsync(0)
  expect(downloads.states['event:4'].phase).toBe('running')
  expect(downloads.jobs['event:4'].status).toBe('running')
  told = job(4, 'downloaded', { updated_at: '2026-12-22 10:06:00' })
  await vi.advanceTimersByTimeAsync(POLL_MS)
  await again
  expect(downloads.states['event:4'].phase).toBe('downloaded')
})

test('a job seen in the queue before the answer to its request counts once', async () => {
  vi.useFakeTimers()
  let answer = () => {}
  let done = false
  stubEngine({
    [BATCH]: async () => {
      await new Promise<void>((resolve) => { answer = resolve })
      return { jobs: [job(1, 'queued')] }
    },
    'GET /api/acquisition/jobs': () =>
      done ? { active: [], recent: [job(1, 'downloaded')] } : { active: [job(1, 'running')], recent: [] },
  })
  const downloads = useDownloadsStore()
  const run = downloads.run([{ scope: 'event', row_id: 1 }])
  await vi.advanceTimersByTimeAsync(0)
  const resumed = downloads.resume()
  await vi.advanceTimersByTimeAsync(0)
  answer()
  await vi.advanceTimersByTimeAsync(0)
  expect(downloads.total).toBe(1)
  done = true
  await vi.advanceTimersByTimeAsync(POLL_MS * 2)
  await resumed
  expect(await run).toEqual({ ok: 1, failed: 0 })
  expect([downloads.finished, downloads.done, downloads.total]).toEqual([1, 0, 0])
})

test('a job too old to be told is not running for ever', async () => {
  const recent = Array.from({ length: 200 }, (_, i) => job(500 - i, 'downloaded'))
  stubEngine({ 'GET /api/acquisition/jobs': { active: [], recent } })
  const downloads = useDownloadsStore()
  downloads.record(job(3, 'running') as Parameters<typeof downloads.record>[0])
  downloads.record(job(2, 'failed') as Parameters<typeof downloads.record>[0])
  await downloads.look()
  expect(downloads.states['event:3']).toBeUndefined()
  expect(downloads.states['event:2'].phase).toBe('failed') // that one is over: still true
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

test('a batch that is refused says so once, and marks none of its tracks', async () => {
  stubEngine({ [BATCH]: () => Response.json({ error: 'conflict', message: 'drive_unplugged' }, { status: 409 }) })
  const downloads = useDownloadsStore()
  const failed = { phase: 'failed' as const, error: 'boom' }
  downloads.states['event:1'] = failed
  const items = [{ scope: 'event' as const, row_id: 1 }, { scope: 'event' as const, row_id: 2 }]
  expect(await downloads.run(items)).toEqual({
    ok: 0, failed: 2, refused: expect.stringContaining('drive of this file is not plugged in'),
  })
  expect(downloads.states).toEqual({ 'event:1': failed })
  // alone, the reason is about this very track
  expect(await downloads.run(items.slice(1))).toEqual({ ok: 0, failed: 1 })
  expect(downloads.states['event:2'].error).toContain('not plugged in')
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
