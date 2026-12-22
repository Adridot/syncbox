import { flushPromises } from '@vue/test-utils'
import { afterEach, expect, test, vi } from 'vitest'

import { button, press, show, stubEngine } from '../../__tests__/engine'
import type { PerformanceDetail, PerformanceSummary } from '../../api/types'
import PerformancesScreen from '../PerformancesScreen.vue'

afterEach(() => vi.unstubAllGlobals())

const gig = (id: number, over: Partial<PerformanceSummary> = {}): PerformanceSummary => ({
  id,
  name: null,
  hidden: 0,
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

test('gigs are told from tests by their length, unless named, live or hidden', async () => {
  const live = gig(6, { track_count: 2 })
  const { wrapper } = await open(
    [
      live,
      gig(1),
      gig(2, { track_count: 24 }),
      gig(3, { track_count: 25 }),
      gig(4, { track_count: 5, name: 'Short but real' }),
      gig(5, { hidden: 1 }),
    ],
    {},
    { 'GET /api/performances/live': { active: true, performance: live, tracks: [] } },
  )
  expect(wrapper.findAll('.split-head .filter').map((one) => one.text())).toEqual(['Gigs 4', 'All 6'])
  expect(wrapper.findAll('.split-item')).toHaveLength(4)
  expect(wrapper.get('.split-item .state').text()).toBe('Playing now, 2 tracks')
  await press(wrapper, 'All')
  expect(wrapper.findAll('.split-item')).toHaveLength(6)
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

test('the playlist created says where it is, and what is not in it', async () => {
  const { wrapper } = await open([gig(1)], {}, {
    'POST /api/performances/1/export-playlist': {
      playlist: 'Summer Set',
      folder: 'Historiques',
      tracks: 78,
      spotify_revived: 1,
      spotify_recovered: 2,
      skipped_missing: 1,
    },
  })
  await press(wrapper, 'Create the Rekordbox playlist')
  await flushPromises()
  const said = wrapper.get('.notice').text()
  expect(said).toContain('Playlist “Summer Set” created in the folder “Historiques”, with 78 tracks.')
  expect(said).toContain('3 tracks have no file any more')
  expect(said).toContain('1 track is no longer in your collection')
})
