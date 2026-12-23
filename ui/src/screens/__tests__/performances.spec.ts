import { flushPromises } from '@vue/test-utils'
import { afterEach, expect, test, vi } from 'vitest'

import { type Shown, button, press, refuse, show, stubEngine } from '../../__tests__/engine'
import type { PerformanceDetail, PerformanceSummary } from '../../api/types'
import PerformancesScreen from '../PerformancesScreen.vue'

afterEach(() => vi.unstubAllGlobals())

const gig = (id: number, over: Partial<PerformanceSummary> = {}): PerformanceSummary => ({
  id,
  name: null,
  hidden: 0,
  favorite: 0,
  played_on: null,
  started_at: '2026-10-10 19:00:00',
  ended_at: '2026-10-11 01:00:00',
  track_count: 80,
  session_count: 1,
  cuts: [],
  bulk_import: 0,
  ...over,
})

async function open(
  performances: PerformanceSummary[],
  over: Partial<PerformanceDetail> = {},
  routes: Parameters<typeof stubEngine>[0] = {},
) {
  const calls = stubEngine({
    'GET /api/performances': { performances },
    'GET /api/performances/live': { active: false, performance: null, tracks: [] },
    ...Object.fromEntries(
      performances.map((one) => [
        `GET /api/performances/${one.id}`,
        { ...one, tracks: [], event: null, ...over },
      ]),
    ),
    ...routes,
  })
  const wrapper = await show(PerformancesScreen)
  return { wrapper, calls }
}
const patched = (calls: ReturnType<typeof stubEngine>) =>
  calls.filter((call) => call.method === 'PATCH').map((call) => call.body)

const listed = (wrapper: Shown) => wrapper.findAll('.split-item .name').map((one) => one.text())
const headings = (wrapper: Shown) => wrapper.findAll('.year').map((one) => one.text())

test('sets of 10 tracks show, and shorter ones when named, starred or in progress', async () => {
  const live = gig(6, { track_count: 2 })
  const { wrapper } = await open(
    [
      live,
      gig(1),
      gig(2, { track_count: 9 }),
      gig(3, { track_count: 10 }),
      gig(4, { track_count: 5, name: 'Short but real' }),
      gig(5, { hidden: 1 }),
      gig(7, { track_count: 3, favorite: 1, started_at: '2025-06-01 19:00:00' }),
    ],
    {},
    { 'GET /api/performances/live': { active: true, performance: live, tracks: [] } },
  )
  const size = wrapper.get('.split-head select')
  expect(size.findAll('option').map((one) => one.text())).toEqual([
    '10 tracks or more (5)', '25 tracks or more (4)', 'All sets (7)',
  ])
  expect(headings(wrapper)).toEqual(['Playing now', 'Favorites', '2026'])
  expect(wrapper.findAll('.split-item')).toHaveLength(5)
  expect(wrapper.get('.split-item .state').text()).toBe('Playing now, 2 tracks')
  await size.setValue(25)
  expect(wrapper.findAll('.split-item')).toHaveLength(4)
  // the way back to the 18 tracks one is looking for
  expect(wrapper.get('.split-foot').text()).toContain('3 shorter or hidden sets')
  await press(wrapper, 'Show all')
  expect(wrapper.findAll('.split-item')).toHaveLength(7)
  expect(wrapper.find('.split-foot').exists()).toBe(false)
})

test('the open set stays, whatever is asked of the list, and hiding it can be undone', async () => {
  const sets = [gig(1, { name: 'Long' }), gig(2, { track_count: 18, started_at: '2026-10-09 19:00:00' })]
  const { wrapper, calls } = await open(sets, {}, {
    'PATCH /api/performances/2': (body) => (Object.assign(sets[1], { hidden: Number(body.hidden) }), sets[1]),
    'GET /api/performances/2': () => ({ ...sets[1], tracks: [], event: null }),
  })
  await wrapper.findAll('.split-item')[1].trigger('click')
  await flushPromises()
  await wrapper.get('.split-head select').setValue(25)
  expect(listed(wrapper)).toHaveLength(2)
  await press(wrapper, 'Hide this set')
  expect(wrapper.get('[aria-current="true"]').text()).toContain('hidden')
  await press(wrapper, 'Stop hiding this set')
  expect(patched(calls)).toEqual([{ hidden: true }, { hidden: false }])
})

test('a star is one press away, and is said to assistive tools', async () => {
  const { wrapper, calls } = await open([gig(1)])
  const star = wrapper.get('[aria-label="Add to favorites"]')
  expect(star.attributes('aria-pressed')).toBe('false')
  await star.trigger('click')
  await flushPromises()
  expect(patched(calls)).toEqual([{ favorite: true }])
})

test('a gig copied from a USB stick says its date is unknown, and takes the real one', async () => {
  const { wrapper, calls } = await open([gig(1, { bulk_import: 1, name: 'Village fair' })])
  expect(wrapper.get('.split-item').text()).toContain('no date')
  expect(wrapper.get('.detail-head .soft').text()).toBe('80 tracks') // neither day nor hours
  const day = wrapper.get<HTMLInputElement>('input[type="date"]')
  // typing 2026 goes through the year 2, a date like any other
  day.element.value = '0002-08-01'
  await day.trigger('change')
  expect(patched(calls)).toEqual([])
  await day.setValue('2026-08-01')
  await day.trigger('change')
  expect(patched(calls).at(-1)).toEqual({ played_on: '2026-08-01' })

  const dated = await open([gig(1, { bulk_import: 1, played_on: '2026-08-01' })])
  expect(dated.wrapper.get('.split-item').text()).toContain('Saturday, August 1')
})

test('the event played that night gives its name in one click', async () => {
  const { wrapper, calls } = await open([gig(1)], {
    event: { id: 3, name: 'Summer Set', played: 41, total: 60 },
  })
  expect(wrapper.get('.hint').text()).toContain('41 of the 60 tracks of the event “Summer Set” were played here.')
  await press(wrapper, 'Name it “Summer Set”')
  expect(patched(calls)).toEqual([{ name: 'Summer Set' }])

  const named = await open([gig(1, { name: 'Mine' })], {
    event: { id: 3, name: 'Summer Set', played: 41, total: 60 },
  })
  expect(button(named.wrapper, 'Name it')).toBeUndefined()
})

const play = (n: number, content = `c${n}`) => ({
  uuid: `u${n}`, content_id: content, title: `Track ${n}`, artist: 'A', spotify_track_id: null,
  played_at: `2026-10-10 19:0${n}:00`, rb_history_name: '',
})
const planned = (n: number, action = 'keep', content = `c${n}`) => ({ uuid: `u${n}`, content_id: content, action })
const plan = (tracks: object[], playlist = '2026-10-10 - Mine') => ({ folder: 'Historiques', playlist, tracks })
const EXPORT = '/api/performances/1/export-playlist'
const posts = (calls: ReturnType<typeof stubEngine>) => calls.filter((call) => call.method === 'POST')
const three = { tracks: [play(1), play(2), play(3, 'c1'), play(4)] }
const reviewed = plan([planned(1), planned(2, 'missing'), planned(3, 'keep', 'c1'), planned(4, 'revive')])

test('the export says where, in which order and what stays out, then sends that very plan once', async () => {
  let answer = (_: object) => {}
  const { wrapper, calls } = await open([gig(1), gig(2)], three, {
    [`GET ${EXPORT}`]: reviewed,
    [`POST ${EXPORT}`]: () => new Promise((resolve) => (answer = resolve)),
  })
  await press(wrapper, 'Review export')
  const panel = wrapper.get('.side-panel')
  for (const said of ['2026-10-10 - Mine', 'Rekordbox / Historiques', 'Tracks3', 'As played', '1 kept', '2A - Track 2'])
    expect(panel.text()).toContain(said)
  // the list stays the reference, and is marked
  expect(wrapper.findAll('.row').map((row) => row.find('.mark').exists() && row.get('.mark').text())).toEqual(
    [false, 'Stays out', false, 'Streamed'])
  expect(button(wrapper, 'Review export')).toBeUndefined() // one accented action
  await press(wrapper, 'Create the playlist of 3 tracks')
  await press(wrapper, 'Creating…')
  expect(posts(calls).map((call) => call.body)).toEqual([{ plan: reviewed }])
  answer({ playlist: '2026-10-10 - Mine', folder: 'Historiques', tracks: 3 })
  await flushPromises()
  expect(wrapper.get('.notice').text()).toContain(
    'Playlist “2026-10-10 - Mine” created in the folder “Historiques”, with 3 tracks.')
  expect(wrapper.find('.side-panel').exists()).toBe(false)
  expect(wrapper.find('.mark').exists()).toBe(false)
  expect(wrapper.findAll('.split-item')[0].attributes('aria-current')).toBe('true')
})

test('a plan that changed is shown again before anything can be sent', async () => {
  let now = reviewed
  const { wrapper, calls } = await open([gig(1)], three, {
    [`GET ${EXPORT}`]: () => now,
    [`POST ${EXPORT}`]: () => refuse(409, 'stale_snapshot'),
  })
  await press(wrapper, 'Review export')
  now = plan([planned(1), planned(2, 'missing'), planned(3, 'keep', 'c1'), planned(4, 'missing')])
  await press(wrapper, 'Create the playlist')
  const panel = wrapper.get('.side-panel')
  expect(panel.text()).toContain('Nothing was written')
  expect(panel.get('ul').text()).toBe('4A - Track 4Stays out')
  expect(button(wrapper, 'Create the playlist')).toBeUndefined()
  await press(wrapper, 'Review the new plan')
  expect(button(wrapper, 'Create the playlist of 2 tracks')).toBeDefined()
  expect(posts(calls)).toHaveLength(1)
})

test.each([
  ['written', '2026-10-10 - Mine (2)', 'created in the folder'],
  ['not written', '2026-10-10 - Mine', 'Nothing was written'],
])('an answer that got lost is settled by what the collection holds: %s', async (_, playlist, said) => {
  let sent = false
  const { wrapper, calls } = await open([gig(1)], three, {
    [`GET ${EXPORT}`]: () => (sent ? { ...reviewed, playlist } : reviewed),
    [`POST ${EXPORT}`]: () => {
      sent = true
      throw new TypeError('Load failed')
    },
  })
  await press(wrapper, 'Review export')
  await press(wrapper, 'Create the playlist')
  await flushPromises()
  expect(wrapper.text()).toContain(said)
  expect(posts(calls)).toHaveLength(1)
})

test('while another set is read, nothing can still act on the one that was left', async () => {
  let answer = (_: object) => {}
  const { wrapper } = await open([gig(1), gig(2)], {}, {
    'GET /api/performances/2': () => new Promise((resolve) => (answer = resolve)),
  })
  await wrapper.findAll('.split-item')[1].trigger('click')
  expect(wrapper.find('.star').exists()).toBe(false)
  answer({ ...gig(2), tracks: [], event: null })
  await flushPromises()
  expect(wrapper.find('.star').exists()).toBe(true)
})

test('a plan is never carried over to another set', async () => {
  const { wrapper } = await open([gig(1), gig(2)], three, { [`GET ${EXPORT}`]: reviewed })
  await press(wrapper, 'Review export')
  await wrapper.findAll('.split-item')[1].trigger('click')
  await flushPromises()
  expect(wrapper.find('.side-panel').exists()).toBe(false)
})

test('a track that comes in live moves nothing of what is read', async () => {
  vi.useFakeTimers()
  try {
    const live = gig(1, { track_count: 2, name: 'Tonight' })
    const tracks = [play(1), play(2)]
    let down = false
    const { wrapper } = await open([live], {}, {
      'GET /api/performances/live': { active: true, performance: live, tracks: [] },
      'GET /api/performances/1': () => {
        if (down) throw new TypeError('Load failed')
        return { ...live, tracks: [...tracks], event: null }
      },
    })
    const list = wrapper.get('ol').element
    const rows = wrapper.findAll('.row').map((row) => row.element)
    list.scrollTop = 40
    tracks.push(play(3))
    await vi.advanceTimersByTimeAsync(30_000)
    expect(wrapper.findAll('.row')).toHaveLength(3)
    expect(wrapper.findAll('.row').slice(0, 2).map((row) => row.element)).toEqual(rows)
    expect([wrapper.get('ol').element, list.scrollTop]).toEqual([list, 40])
    // the engine that stops answering does not take the set away
    down = true
    await vi.advanceTimersByTimeAsync(30_000)
    expect(wrapper.findAll('.row')).toHaveLength(3)
    expect(wrapper.get('.notice').attributes('role')).toBe('alert')
  } finally {
    vi.useRealTimers()
  }
})
