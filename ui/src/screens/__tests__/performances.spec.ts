import { flushPromises } from '@vue/test-utils'
import { afterEach, expect, test, vi } from 'vitest'

import { type Shown, button, press, refuse, show, stubEngine } from '../../__tests__/engine'
import type { PerformanceDetail, PerformanceSummary } from '../../api/types'
import { useStatusStore } from '../../stores/status'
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
  const copied = gig(1, { bulk_import: 1, name: 'Village fair' })
  const { wrapper, calls } = await open([copied], {}, { 'PATCH /api/performances/1': { ...copied, favorite: 1 } })
  expect(wrapper.get('.split-item').text()).toContain('no date')
  expect(wrapper.get('.detail-head .soft').text()).toBe('80 tracks') // neither day nor hours
  const day = wrapper.get<HTMLInputElement>('input[type="date"]')
  expect(day.classes()).toContain('unset') // WebKit would show today
  // the screen changes around it, as it does every 30 s: what is typed stays
  day.element.value = '2026-08-01'
  await wrapper.get('[aria-label="Add to favorites"]').trigger('click')
  await flushPromises()
  expect(day.element.value).toBe('2026-08-01')
  calls.length = 0
  // typing 2026 goes through the year 2, a date like any other
  day.element.value = '0002-08-01'
  await day.trigger('change')
  expect(patched(calls)).toEqual([])
  await day.setValue('2026-08-01')
  await day.trigger('change')
  expect(patched(calls).at(-1)).toEqual({ played_on: '2026-08-01' })

  const dated = await open([gig(1, { bulk_import: 1, played_on: '2026-08-01' })])
  expect(dated.wrapper.get('.split-item').text()).toContain('Saturday, August 1')
  expect(dated.wrapper.get('input[type="date"]').classes()).not.toContain('unset')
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

/** Opens the review, and lets the time of a double click go by. */
async function review(wrapper: Shown) {
  vi.useFakeTimers()
  await press(wrapper, 'Review export')
  await vi.advanceTimersByTimeAsync(500)
  vi.useRealTimers()
}

test('the second click of a double click on the review does not write', async () => {
  vi.useFakeTimers()
  try {
    const { wrapper, calls } = await open([gig(1)], three, { [`GET ${EXPORT}`]: reviewed })
    await press(wrapper, 'Review export')
    await vi.advanceTimersByTimeAsync(499)
    await press(wrapper, 'Create the playlist')
    expect(posts(calls)).toHaveLength(0)
    await vi.advanceTimersByTimeAsync(1)
    await press(wrapper, 'Create the playlist')
    expect(posts(calls)).toHaveLength(1)
  } finally {
    vi.useRealTimers()
  }
})

test('the export says where, in which order and what stays out, then sends that very plan once', async () => {
  let answer = (_: object) => {}
  const { wrapper, calls } = await open([gig(1), gig(2)], three, {
    [`GET ${EXPORT}`]: reviewed,
    [`POST ${EXPORT}`]: () => new Promise((resolve) => (answer = resolve)),
  })
  await review(wrapper)
  const panel = wrapper.get('.side-panel')
  for (const said of ['2026-10-10 - Mine', 'Rekordbox / Historiques', 'Tracks3', 'As played', '1 kept', '2A - Track 2'])
    expect(panel.text()).toContain(said)
  // the list stays the reference, and is marked
  expect(wrapper.findAll('.row').map((row) => row.find('.mark').exists() && row.get('.mark').text())).toEqual(
    [false, 'Stays out', false, 'Streamed'])
  expect(button(wrapper, 'Review export')).toBeUndefined() // one accented action
  await press(wrapper, 'Create the playlist of 3 tracks')
  await press(wrapper, 'Creating…')
  // nobody leaves before knowing how it ended
  await panel.trigger('keydown', { key: 'Escape' })
  await panel.get('[aria-label="Close the panel"]').trigger('click')
  await wrapper.findAll('.split-item')[1].trigger('click')
  expect(wrapper.find('.side-panel').exists()).toBe(true)
  expect(wrapper.get('.split').classes()).toContain('with-panel') // in a small window the list is aside
  expect(posts(calls).map((call) => call.body)).toEqual([{ plan: reviewed }])
  answer({ playlist: '2026-10-10 - Mine', folder: 'Historiques', tracks: 3 })
  await flushPromises()
  expect(wrapper.get('.notice').text()).toContain(
    'Playlist “2026-10-10 - Mine” created in the folder “Historiques”, with 3 tracks.')
  expect(wrapper.find('.side-panel').exists()).toBe(false)
  expect(wrapper.get('.split').classes()).not.toContain('with-panel') // and it is back
  expect(wrapper.find('.mark').exists()).toBe(false)
  expect(wrapper.findAll('.split-item')[0].attributes('aria-current')).toBe('true')
})

test('a plan that changed is shown again before anything can be sent', async () => {
  let now = reviewed
  const { wrapper, calls } = await open([gig(1)], three, {
    [`GET ${EXPORT}`]: () => now,
    [`POST ${EXPORT}`]: () => refuse(409, 'stale_snapshot'),
  })
  await review(wrapper)
  now = plan([planned(1), planned(2, 'missing'), planned(3, 'keep', 'c1'), planned(4, 'missing')])
  await press(wrapper, 'Create the playlist')
  const panel = wrapper.get('.side-panel')
  expect(panel.text()).toContain('Nothing was written')
  expect(panel.get('ul').text()).toBe('#4A - Track 4Stays out')
  expect(button(wrapper, 'Create the playlist')).toBeUndefined()
  await press(wrapper, 'Review the new plan')
  expect(button(wrapper, 'Create the playlist of 2 tracks')).toBeDefined()
  expect(posts(calls)).toHaveLength(1)
})

/** An engine whose answer to the export gets lost, with the set renamed since. */
function cut(written: boolean) {
  const engine = { sent: false, down: false }
  return Object.assign(engine, {
    routes: {
      [`GET ${EXPORT}`]: (_: object, query: URLSearchParams) => {
        if (engine.down) return refuse(500, 'internal_error')
        if (query.has('written')) return { written: written && query.get('written') === reviewed.playlist }
        return engine.sent ? { ...reviewed, playlist: '2026-10-10 - Renamed' } : reviewed
      },
      [`POST ${EXPORT}`]: () => {
        engine.sent = true
        throw new TypeError('Load failed')
      },
    },
  })
}

test.each([
  ['written', true, 'Playlist “2026-10-10 - Mine” created in the folder'],
  ['not written, though its name would be another now', false, 'Nothing was written'],
])('an answer that got lost is settled by what the collection holds: %s', async (_, written, said) => {
  const { wrapper, calls } = await open([gig(1)], three, cut(written).routes)
  await review(wrapper)
  await press(wrapper, 'Create the playlist')
  await flushPromises()
  expect(wrapper.text()).toContain(said)
  expect(wrapper.text().includes('created in the folder')).toBe(written)
  expect(posts(calls)).toHaveLength(1)
})

test('closing on an unknown outcome does not forget it: the set is settled before anything else', async () => {
  const engine = cut(true)
  const { wrapper, calls } = await open([gig(1), gig(2)], three, engine.routes)
  await review(wrapper)
  engine.down = true
  await press(wrapper, 'Create the playlist')
  await flushPromises()
  expect(wrapper.get('.side-panel').text()).toContain('The outcome is unknown')
  await wrapper.get('.side-panel').trigger('keydown', { key: 'Escape' })
  await wrapper.findAll('.split-item')[1].trigger('click')
  await flushPromises()
  engine.down = false
  await wrapper.findAll('.split-item')[0].trigger('click')
  await flushPromises()
  await press(wrapper, 'Review export')
  await flushPromises()
  expect(wrapper.get('.notice').text()).toContain('created in the folder')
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

test('the answer of the set that was left comes too late to replace the open one', async () => {
  let late = (_: object) => {}
  let slow = false
  const { wrapper } = await open([gig(1, { name: 'One' }), gig(2, { name: 'Two' })], {}, {
    'GET /api/performances/1': () =>
      slow ? new Promise((resolve) => (late = resolve)) : { ...gig(1, { name: 'One' }), tracks: [], event: null },
  })
  await wrapper.findAll('.split-item')[1].trigger('click')
  await flushPromises()
  slow = true
  await wrapper.findAll('.split-item')[0].trigger('click')
  expect(wrapper.get('.late').text()).toBe('Loading…')
  await wrapper.findAll('.split-item')[1].trigger('click')
  await flushPromises()
  late({ ...gig(1, { name: 'One' }), tracks: [], event: null })
  await flushPromises()
  expect(wrapper.get('h1').text()).toBe('Two')
})

test('a star shows at once, and an older list never takes it back', async () => {
  const answers: Array<(list: object) => void> = []
  let slow = false
  const { wrapper } = await open([gig(1)], {}, {
    'GET /api/performances': () =>
      slow ? new Promise((resolve) => answers.push(resolve)) : { performances: [gig(1)] },
    'PATCH /api/performances/1': { ...gig(1, { favorite: 1 }), tracks: [], event: null },
    'GET /api/performances/1': () => ({ ...gig(1, { favorite: slow ? 1 : 0 }), tracks: [], event: null }),
  })
  slow = true
  await wrapper.get('.star').trigger('click')
  await flushPromises()
  await wrapper.get('.star').trigger('click')
  await flushPromises()
  expect(wrapper.get('.star').attributes('aria-pressed')).toBe('true')
  expect(headings(wrapper)).toEqual(['Favorites'])
  expect(answers).toHaveLength(2)
  answers[1]({ performances: [gig(1, { favorite: 1 })] })
  answers[0]({ performances: [gig(1)] })
  await flushPromises()
  expect(headings(wrapper)).toEqual(['Favorites'])
})

test('when every set is short, the way to them is in the middle of the screen', async () => {
  const { wrapper } = await open([gig(1, { track_count: 3 })])
  expect(wrapper.get('.empty').text()).toContain('All your sets are shorter or hidden.')
  await wrapper.get('.empty button').trigger('click')
  expect(wrapper.findAll('.split-item')).toHaveLength(1)
  expect(wrapper.get('.empty').text()).toBe('Pick a set on the left.')
})

test('a cut engine that comes back tells how the export ended, by itself', async () => {
  const engine = cut(true)
  let dead = false
  const alive = (answer: unknown) => () => {
    if (dead) throw new TypeError('Load failed')
    return answer
  }
  const { wrapper, calls } = await open([gig(1)], three, {
    ...engine.routes,
    [`GET ${EXPORT}`]: (body: object, query: URLSearchParams) =>
      alive(null)() ?? engine.routes[`GET ${EXPORT}`](body, query),
    [`POST ${EXPORT}`]: () => {
      dead = true
      throw new TypeError('Load failed')
    },
    'GET /api/status': alive({ rb_open: false }),
  })
  await review(wrapper)
  const reads = () => calls.filter((call) => call.path === EXPORT && call.method === 'GET').length
  const before = reads()
  vi.useFakeTimers()
  try {
    await press(wrapper, 'Create the playlist')
    expect(wrapper.get('.side-panel').text()).toContain('The outcome is unknown')
    expect(wrapper.find('.field-error').exists()).toBe(false)
    expect(reads()).toBe(before) // nothing to ask to an engine that is not there
    dead = false
    await vi.advanceTimersByTimeAsync(5_000)
    expect(wrapper.get('.notice').text()).toContain('created in the folder')
    expect(posts(calls)).toHaveLength(1)
  } finally {
    vi.useRealTimers()
  }
})

test.each(['rbOpen', 'recoveryPending'] as const)('nothing is sent while %s', async (flag) => {
  const live = gig(1)
  const { wrapper, calls } = await open([live], three, {
    [`GET ${EXPORT}`]: reviewed,
    'GET /api/performances/live': { active: true, performance: live, tracks: [] },
  })
  await review(wrapper)
  useStatusStore()[flag] = true
  await flushPromises()
  const confirm = wrapper.get('.side-panel footer .btn-primary')
  expect(confirm.attributes('disabled')).toBeDefined()
  confirm.element.removeAttribute('disabled') // and the function refuses as well
  await confirm.trigger('click')
  expect(posts(calls)).toHaveLength(0)
  // the set in progress: a plan would not hold
  await wrapper.get('[aria-label="Close the panel"]').trigger('click')
  await flushPromises()
  expect(wrapper.get('.next button').attributes('disabled')).toBeDefined()
})

test('a set renamed during the review needs a new look, an old outcome is old news', async () => {
  let name = 'Mine'
  const { wrapper } = await open([gig(1)], three, {
    [`GET ${EXPORT}`]: () => ({ ...reviewed, playlist: `2026-10-10 - ${name}` }),
    [`POST ${EXPORT}`]: { playlist: '2026-10-10 - Other', folder: 'Historiques', tracks: 3 },
    'PATCH /api/performances/1': () => ({ ...gig(1, { name }), ...three, event: null }),
    'GET /api/performances/1': () => ({ ...gig(1, { name }), ...three, event: null }),
  })
  await review(wrapper)
  name = 'Other'
  await wrapper.get('[aria-label="Add to favorites"]').trigger('click') // any change is read again
  await flushPromises()
  expect(button(wrapper, 'Create the playlist')).toBeUndefined()
  expect(wrapper.get('.side-panel').text()).toContain('Name of the playlist: 2026-10-10 - Other')
  await press(wrapper, 'Review the new plan')
  const told = vi.spyOn(useStatusStore(), 'acknowledge')
  await press(wrapper, 'Create the playlist')
  expect(told).toHaveBeenCalledOnce()
})

test('the replacement on Spotify is part of the plan: another one is a difference', async () => {
  const stream = (id: string) => plan([{ ...planned(1, 'stream'), spotify_track_id: id }])
  let now = stream('a')
  const { wrapper } = await open([gig(1)], { tracks: [play(1)] }, {
    [`GET ${EXPORT}`]: () => now,
    [`POST ${EXPORT}`]: () => refuse(409, 'stale_snapshot'),
  })
  await review(wrapper)
  now = stream('b')
  await press(wrapper, 'Create the playlist')
  expect(wrapper.get('.side-panel ul').text()).toBe('#1A - Track 1Another version or file')
})

test('the keyboard never falls out of the export', async () => {
  const { wrapper } = await open([gig(1), gig(2, { track_count: 3 })], three, {
    [`GET ${EXPORT}`]: reviewed,
    [`POST ${EXPORT}`]: () => refuse(409, 'stale_snapshot'),
  })
  document.body.append(wrapper.element)
  try {
    const focused = () => document.activeElement
    const pressed = async (text: string) => {
      button(wrapper, text)!.element.focus()
      await press(wrapper, text)
    }
    await pressed('Show all')
    expect(focused()).toBe(wrapper.get('.split-head select').element)
    button(wrapper, 'Review export')!.element.focus()
    await review(wrapper)
    expect(focused()).toBe(wrapper.get('.side-panel').element)
    await pressed('Create the playlist') // refused: its button is gone
    expect(focused()).toBe(wrapper.get('.side-panel').element)
    await pressed('Review the new plan')
    expect(focused()).toBe(wrapper.get('.side-panel').element)
    await wrapper.get('.side-panel').trigger('keydown', { key: 'Escape' })
    await flushPromises()
    expect(focused()).toBe(button(wrapper, 'Review export')!.element)
    // from the list too, that keeps the keyboard
    await review(wrapper)
    wrapper.get<HTMLElement>('ol').element.focus()
    await wrapper.get('ol').trigger('keydown', { key: 'Escape' })
    await flushPromises()
    expect(wrapper.find('.side-panel').exists()).toBe(false)
    expect(focused()).toBe(wrapper.get('ol').element)
  } finally {
    wrapper.element.remove()
  }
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

test('the list on the left is one stop for Tab', async () => {
  const { wrapper } = await open([gig(1), gig(2), gig(3)])
  const items = wrapper.findAll<HTMLElement>('.split-item')
  expect(items.length).toBeGreaterThan(1)
  expect(items.filter(({ element }) => element.tabIndex === 0)).toHaveLength(1)
  wrapper.unmount()
})
