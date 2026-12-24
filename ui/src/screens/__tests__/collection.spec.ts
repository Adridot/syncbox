import { flushPromises } from '@vue/test-utils'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'

import { type Shown, button, press, refuse, show, stubEngine } from '../../__tests__/engine'
import type { DuplicateMember, Unreachable } from '../../api/types'
import { useDownloadsStore } from '../../stores/downloads'
import { useStatusStore } from '../../stores/status'
import CollectionScreen from '../CollectionScreen.vue'

afterEach(() => vi.unstubAllGlobals())

async function open(check: string, routes: Parameters<typeof stubEngine>[0]) {
  const calls = stubEngine({
    'GET /api/collection/summary': { tracks: 1515, duplicates: 1, missing: 1, unreachable: 0, untagged: 1, metadata: 1 },
    ...routes,
  })
  const wrapper = await show(CollectionScreen, { check })
  return { wrapper, calls }
}
const sent = (calls: ReturnType<typeof stubEngine>, path: string) =>
  calls.filter((call) => call.path === path && call.method === 'POST').map((call) => call.body)
/** the review opens, the double click guard lets go, and it is confirmed */
async function confirm(wrapper: Shown, opener: string) {
  await press(wrapper, opener)
  vi.advanceTimersByTime(500)
  await flushPromises()
  await wrapper.get('.side-panel footer .btn-primary').trigger('click')
  await flushPromises()
}
beforeEach(() => void vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] }))
afterEach(() => void vi.useRealTimers())

test('the screen opens on the first check that found something', async () => {
  let summary = { tracks: 1515, duplicates: 0, missing: 0, unreachable: 0, untagged: 2, metadata: 106 }
  const routes = {
    'GET /api/collection/summary': () => summary,
    'GET /api/untagged': { tracks: [] },
    'GET /api/mytags': { tags: [] },
  }
  const { wrapper } = await open('', routes)
  expect(wrapper.get('.total').text()).toBe('1515 tracks in Rekordbox')
  expect(wrapper.get('[aria-current="page"]').text()).toContain('No tag')
  expect(wrapper.get('.split-detail').text()).toContain('Every track has at least one tag.')

  summary = { tracks: 1515, duplicates: 0, missing: 0, unreachable: 0, untagged: 0, metadata: 0 }
  const fine = await open('', routes)
  expect(fine.wrapper.get('.empty h2').text()).toBe('Nothing to fix')
  expect(fine.wrapper.find('.empty .cue').exists()).toBe(false)
  summary = { ...summary, unreachable: 2 }
  expect((await open('', routes)).wrapper.get('.empty .cue').text()).toContain('2 files are out of reach')
})

const copy = (content_id: string, over: Partial<DuplicateMember> = {}): DuplicateMember => ({
  content_id,
  title: 'Song',
  artist: 'Artist',
  duration_ms: 200_000,
  bit_rate: 320,
  file_path: `/music/${content_id}.mp3`,
  file_missing: false,
  play_count: 0,
  cue_count: 0,
  tags: [],
  tag_ids: over.tags ?? [],
  ...over,
})
const tour: Unreachable = { reason: 'drive_unplugged', name: 'TOUR' }

const group = (key: string, members: DuplicateMember[], blocked_reason: string | null | undefined = null) => ({
  key, warning: false, blocked_reason, members, keeper: { content_id: members[0].content_id, reason: 'quality' },
})
const club = (...positions: number[]) => [{ id: '7', name: 'Club', positions }]

test('duplicates: the merge is read before it is written, then the next group comes', async () => {
  let groups = [
    group('v', [copy('x', { title: 'Velours', cue_count: 1 }), copy('y', { title: 'Velours', cue_count: 2 })], 'multiple_cued_tracks'),
    group('k', [
      copy('a', { cue_count: 2, tags: ['House'], playlists: club(2) }),
      copy('b', { play_count: 3, tags: ['House', 'Favoris'], playlists: club(3, 8) }),
    ]),
  ]
  const { wrapper, calls } = await open('duplicates', {
    'GET /api/duplicates': () => ({ fingerprint: [['1700000000000000000', '4096']], groups }),
    'POST /api/duplicates/resolve': () => { groups = groups.slice(0, 1); return {} },
  })
  // the first that can be merged, not the first of the list
  expect(wrapper.get('h2').text()).toBe('Artist - Song')
  expect(wrapper.findAll('optgroup').map((one) => one.attributes('label'))).toEqual([
    'Can be merged (1)', 'To check in Rekordbox (1)',
  ])
  expect(wrapper.get('table').text()).toContain('Club (3, 8)')

  await press(wrapper, 'Review the merge')
  const panel = wrapper.get('.side-panel').text()
  for (const said of [
    'Copy A takes the place of copy B', '2, from copy A', '+ Favoris', 'Positions 3 and 8', 'A is already at 2',
    '3 plays counted on what is replaced are not carried over.', '/music/a.mp3', '/music/b.mp3',
    'No audio file is moved or deleted',
  ]) expect(panel).toContain(said)
  // the second click of a double click writes nothing
  await wrapper.get('.side-panel footer .btn-primary').trigger('click')
  await flushPromises()
  expect(sent(calls, '/api/duplicates/resolve')).toHaveLength(0)
  await wrapper.get('.side-panel').trigger('keydown', { key: 'Escape' })
  expect(wrapper.find('.side-panel').exists()).toBe(false)

  await confirm(wrapper, 'Review the merge')
  expect(sent(calls, '/api/duplicates/resolve')).toEqual([
    { keeper_content_id: 'a', loser_content_ids: ['b'], fingerprint: [['1700000000000000000', '4096']] },
  ])
  expect(wrapper.find('.side-panel').exists()).toBe(false)
  expect(wrapper.get('.notice').text()).toBe('“Artist - Song”: 1 duplicate merged. All audio files kept.')
  expect(wrapper.get('h2').text()).toBe('Artist - Velours')
  expect(wrapper.text()).toContain('Several copies have cue points')

  await press(wrapper, 'Not duplicates')
  expect(sent(calls, '/api/duplicates/dismiss')).toEqual([{ group_key: 'v' }])
})

test('only an available copy with the group’s cue points can be kept', async () => {
  const { wrapper, calls } = await open('duplicates', {
    'GET /api/duplicates': {
      fingerprint: [['1', '4096']],
      groups: [group('g', [copy('a', { cue_count: 3 }), copy('b'), copy('c', { file_missing: true, unreachable: tour })])],
    },
  })
  const copies = wrapper.findAll<HTMLInputElement>('input[type="radio"]')
  const merge = () => button(wrapper, 'Review the merge')!.attributes('disabled')
  expect(wrapper.text()).toContain('On the drive “TOUR”, not plugged in')
  await copies[1].setValue()
  expect(merge()).toBeDefined()
  expect(wrapper.text()).toContain('Select the copy with cue points')
  await copies[2].setValue()
  expect(merge()).toBeDefined()
  expect(wrapper.text()).toContain('The selected file is unavailable.')
  await copies[0].setValue()
  expect(merge()).toBeUndefined()
  await confirm(wrapper, 'Review the merge')
  expect(sent(calls, '/api/duplicates/resolve')).toHaveLength(1)
})

const threeGroups = () => ['one', 'two', 'three'].map((title) =>
  group(title, [copy(`${title}-a`, { title }), copy(`${title}-b`, { title })]))
test('the copy the user picked is kept, and the group that follows comes next', async () => {
  let groups = [group('g', [copy('a'), copy('b'), copy('c')]), ...threeGroups()]
  const { wrapper, calls } = await open('duplicates', {
    'GET /api/duplicates': () => ({ fingerprint: 'f', groups }),
    'POST /api/duplicates/resolve': () => { groups = groups.slice(1); return {} },
    'POST /api/duplicates/dismiss': (body) => { groups = groups.filter(({ key }) => key !== body.group_key); return {} },
  })
  await wrapper.findAll<HTMLInputElement>('input[type="radio"]')[1].setValue()
  await confirm(wrapper, 'Review the merge')
  expect(sent(calls, '/api/duplicates/resolve')).toEqual([
    { keeper_content_id: 'b', loser_content_ids: ['a', 'c'], fingerprint: 'f' },
  ])
  await wrapper.get('select').setValue('two')
  await press(wrapper, 'Not duplicates')
  expect(wrapper.get('.notice').text()).toContain('“Artist - two”')
  expect(wrapper.get('h2').text()).toBe('Artist - three') // not back to the first
})

test('a merge that became impossible says why, and has no button to confirm', async () => {
  let b = copy('b')
  const { wrapper, calls } = await open('duplicates', {
    'GET /api/duplicates': () => ({ fingerprint: b.cue_count ? 'new' : 'old', groups: [group('g', [copy('a', { cue_count: 2 }), b])] }),
    'POST /api/duplicates/resolve': () => {
      b = copy('b', { cue_count: 4, tags: ['House'] })
      return refuse(409, 'stale_snapshot')
    },
  })
  const panel = () => wrapper.get('.side-panel')
  // the other copy is picked while the review is open
  await press(wrapper, 'Review the merge')
  const copies = wrapper.findAll<HTMLInputElement>('input[type="radio"]')
  await copies[1].setValue()
  await press(wrapper, 'Review the new plan')
  expect(panel().text()).toContain('Select the copy with cue points')
  expect(panel().find('footer').exists()).toBe(false)
  await copies[0].setValue()
  await press(wrapper, 'Review the new plan')
  vi.advanceTimersByTime(500)
  await flushPromises()
  // it gained cue points in Rekordbox: named, then refused
  await panel().get('footer .btn-primary').trigger('click')
  await flushPromises()
  expect(panel().findAll('li').map((line) => line.text())).toEqual([expect.stringContaining('b.mp3')])
  await press(wrapper, 'Review the new plan')
  expect(panel().text()).toContain('Select the copy with cue points')
  expect(panel().find('footer').exists()).toBe(false)
  expect(sent(calls, '/api/duplicates/resolve')).toHaveLength(1)
})

test('the review says all the engine would do, and what it could not look at', async () => {
  const { wrapper } = await open('duplicates', {
    'GET /api/duplicates': {
      fingerprint: 'f',
      groups: [group('g', [
        copy('a', { tags: ['House'], tag_ids: ['1'] }),
        copy('b', { tags: ['House'], tag_ids: ['2'], bit_rate: 1411, file_missing: true, unreachable: tour }),
      ])],
    },
  })
  await press(wrapper, 'Review the merge')
  const panel = wrapper.get('.side-panel').text()
  expect(panel).toContain('+ House') // another tag, of the same name
  expect(panel).toContain('On the drive “TOUR”, not plugged in')
  expect(panel).toContain('compare their quality')
  await press(wrapper, 'Check now')
  expect(wrapper.get('.notice').text()).toBe('Checked: 1 file is still out of reach.')
})

test('a copy that would replace one chosen by hand is refused before the review', async () => {
  const { wrapper } = await open('duplicates', {
    'GET /api/duplicates': { fingerprint: 'f', groups: [group('g', [copy('a', { replaces_selection: true }), copy('b')])] },
  })
  const merge = () => button(wrapper, 'Review the merge')!.attributes('disabled')
  expect(wrapper.text()).toContain('You chose one of the replaced copies')
  expect(merge()).toBeDefined()
  await wrapper.findAll<HTMLInputElement>('input[type="radio"]')[1].setValue()
  expect(merge()).toBeUndefined()
})

test('a merge cut short is diagnosed, and the screen is as usable as before', async () => {
  const { wrapper } = await open('duplicates', {
    'GET /api/duplicates': { fingerprint: 'f', groups: threeGroups() },
    'GET /api/status': {},
    'POST /api/duplicates/resolve': () => refuse(409, 'link_recovery_required'),
  })
  await confirm(wrapper, 'Review the merge')
  expect(useStatusStore().diagnosing).toBe(true)
  expect(wrapper.find('.side-panel').exists()).toBe(false)
  for (const name of ['Review the merge', 'Not duplicates'])
    expect(button(wrapper, name)!.attributes('disabled')).toBeUndefined()
  expect(wrapper.get('select').attributes('disabled')).toBeUndefined()
})

test('a panel left open gives its room back, and takes it again', async () => {
  const { wrapper } = await open('duplicates', {
    'GET /api/duplicates': { fingerprint: 'f', groups: threeGroups() },
    'GET /api/missing/collection': { entries: [] },
  })
  const wide = () => wrapper.get('.split').classes('with-panel')
  await press(wrapper, 'Review the merge')
  expect(wide()).toBe(true)
  await wrapper.setProps({ check: 'missing' })
  await flushPromises()
  expect(wide()).toBe(false)
  await wrapper.setProps({ check: 'duplicates' })
  await flushPromises()
  expect(wide()).toBe(true)
})

test.each([
  ['incompatible_metadata', 'track details conflict'],
  ['multiple_cued_tracks', 'Several copies have cue points'],
  ['no_available_file', 'No audio file is available'],
  ['cued_file_unavailable', 'copy with cue points is unavailable'],
  [undefined, 'Restart Syncbox'],
])('the merge is blocked with an explanation for %s', async (blocked_reason, message) => {
  const { wrapper } = await open('duplicates', {
    'GET /api/duplicates': {
      fingerprint: [['1', '4096']],
      groups: [{ ...group('g', [copy('a'), copy('b')]), blocked_reason }],
    },
  })
  expect(wrapper.text()).toContain(message)
  expect(button(wrapper, 'Review the merge')!.attributes('disabled')).toBeDefined()
})

test('tracks without a tag: only those given one are written, once read again', async () => {
  const track = (content_id: string, category: string) => ({ content_id, title: content_id, artist: null, category })
  const { wrapper, calls } = await open('untagged', {
    'GET /api/untagged': { tracks: [track('a', 'review'), track('b', 'dup_of_tagged')], fingerprint: 'f' },
    'GET /api/mytags': { tags: [{ name: 'House', category: 'Genre' }] },
    'GET /api/missing/collection': { entries: [] },
  })
  expect(button(wrapper, 'Review')).toBeUndefined() // nothing picked, nothing to review
  expect(wrapper.findAll('.row-note').map((note) => note.text())).toEqual([
    'Another copy of this track has tags.',
  ])
  await wrapper.get('select').setValue('House')
  // another check, and back: what was picked is still there
  await wrapper.setProps({ check: 'missing' })
  await flushPromises()
  await wrapper.setProps({ check: 'untagged' })
  await flushPromises()
  await press(wrapper, 'Review 1 track')
  expect(wrapper.findAll('.side-panel li').map((line) => line.text())).toEqual(['a + House'])
  await press(wrapper, '') // closes the panel: the button with a cross
  await confirm(wrapper, 'Review 1 track')
  expect(sent(calls, '/api/untagged/tag')).toEqual([{ tags: { a: ['House'] }, fingerprint: 'f' }])
})

test('a track out of reach can be tagged, not removed', async () => {
  const track = (content_id: string, unreachable: Unreachable | null) =>
    ({ content_id, title: content_id, artist: null, category: 'review', unreachable })
  const { wrapper } = await open('untagged', {
    'GET /api/untagged': { tracks: [track('here', null), track('far', tour)], fingerprint: 'f' },
    'GET /api/mytags': { tags: [{ name: 'House', category: 'Genre' }] },
  })
  const rows = wrapper.findAll('.row')
  expect(rows.map((row) => row.text().includes('Remove from Rekordbox'))).toEqual([true, false])
  expect(rows[1].get('.row-note').text()).toBe('On the drive “TOUR”, not plugged in')
  expect(rows[1].find('select').exists()).toBe(true)
})

test('nothing can be changed while it is being written, and nothing says it was not', async () => {
  for (const [check, opener, routes] of [
    ['untagged', 'Review 1 track', {
      'GET /api/untagged': { tracks: [{ content_id: 'a', title: 'a', artist: null, category: 'review' }], fingerprint: 'f' },
      'GET /api/mytags': { tags: [{ name: 'House', category: 'Genre' }] },
      'POST /api/untagged/tag': () => new Promise(() => {}),
    }],
    ['metadata', 'Review 1 fix', { 'GET /api/smartfixes': oneFix('f'), [WRITE]: () => new Promise(() => {}) }],
  ] as const) {
    const { wrapper } = await open(check, routes)
    if (check === 'untagged') await wrapper.get('select').setValue('House')
    await confirm(wrapper, opener)
    const controls = wrapper.findAll('.split-detail :is(input, select, .tag button)')
    expect(controls.length).toBeGreaterThan(1)
    for (const one of controls) expect(one.attributes('disabled')).toBeDefined()
    // a click that was already on its way: trigger() skips what is disabled
    if (check === 'metadata') controls[1].element.dispatchEvent(new Event('change'))
    await flushPromises()
    expect(wrapper.text()).toContain('Applying…')
    expect(wrapper.text()).not.toContain('Nothing was written')
  }
})

test('a track tagged elsewhere meanwhile is not said to be removed', async () => {
  const { wrapper } = await open('untagged', {
    'GET /api/untagged': { tracks: [{ content_id: 'a', title: 'a', artist: null, category: 'junk' }], fingerprint: 'f' },
    'GET /api/mytags': { tags: [] },
    'POST /api/untagged/delete': { soft_deleted: [], skipped: [{ content_id: 'a', reason: 'tagged' }] },
  })
  await press(wrapper, 'Remove from Rekordbox…')
  await wrapper.get('.modal .btn-danger').trigger('click')
  await flushPromises()
  expect(wrapper.get('[role="alert"]').text()).toContain('Nothing was written')
})

const change = (content_id: string, field: string, after: string) => ({ content_id, field, before: '', after })
test('titles: what is unticked is left alone, the rest is written to the letter', async () => {
  const payload = [
    change('a', 'title', 'Song'),
    change('a', 'artist', 'Artist, Guest'),
    change('b', 'title', 'Voyage Voyage'),
    change('c', 'remixer', 'DJ X'),
  ]
  const { wrapper, calls } = await open('metadata', {
    'GET /api/smartfixes': {
      fingerprint: 'f1',
      payload,
      tracks: {
        a: { title: 'Song (feat. Guest)', artist: 'Artist' },
        b: { title: 'Voyage  Voyage', artist: 'Desireless' },
        c: { title: 'Tune (DJ X Remix)', artist: 'Zed' },
      },
    },
  })
  const rows = wrapper.findAll('label.row')
  expect(rows.map((row) => row.text())).toEqual([
    'Artist - Song (feat. Guest)Artist, Guest - Song',
    // two texts that look alike need a word
    'Desireless - Voyage  VoyageDesireless - Voyage Voyage without the extra spaces and odd characters',
    'Zed - Tune (DJ X Remix)  Remixer: DJ X',
  ])
  await rows[0].get('input').setValue(false)
  await confirm(wrapper, 'Review 2 fixes')
  expect(sent(calls, '/api/smartfixes/execute')).toEqual([{ payload: payload.slice(2), fingerprint: 'f1' }])
})

test('an entry whose file is gone leaves Rekordbox only after a clear question', async () => {
  const { wrapper, calls } = await open('missing', {
    'GET /api/missing/collection': {
      entries: [
        { scope: 'collection', id: '42', title: 'Lost', artist: 'Artist', file_path: '/x/lost.mp3', purchase_links: [], relink_candidates: [] },
      ],
    },
  })
  await press(wrapper, 'Remove from Rekordbox…')
  expect(wrapper.get('.modal').text()).toContain('Its cue points, its tags and its place in the playlists go with it.')
  expect(sent(calls, '/api/missing/collection/42/remove')).toHaveLength(0)
  await wrapper.get('.modal .btn-danger').trigger('click')
  await flushPromises()
  expect(sent(calls, '/api/missing/collection/42/remove')).toHaveLength(1)
})

const entry = (id: string, unreachable: Unreachable | null) => ({
  scope: 'collection', id, title: id, artist: null, file_path: `/x/${id}.mp3`, unreachable,
  purchase_links: [], relink_candidates: [],
})
test('an unplugged drive is named, and costs none of its tracks', async () => {
  const { wrapper, calls } = await open('missing', {
    'GET /api/missing/collection': { entries: [entry('far', tour), entry('lost', null)] },
  })
  expect(wrapper.get('.hint').text()).toContain('The drive TOUR is not plugged in. Its files are not lost.')
  const rows = wrapper.findAll('.row')
  expect(rows.map((row) => row.text().includes('Remove from Rekordbox'))).toEqual([true, false])
  expect(rows[1].text()).toContain('On the drive “TOUR”, not plugged in')
  await press(wrapper, 'Check now')
  expect(calls.filter((call) => call.path === '/api/missing/collection')).toHaveLength(2)
  expect(wrapper.get('.notice').text()).toBe('Checked: 1 file is still out of reach.')
})

test('a music folder that moved and a file that cannot be read are no unplugged drives', async () => {
  const { wrapper } = await open('missing', {
    'GET /api/missing/collection': { entries: [
      entry('a', { reason: 'storage_unavailable', name: '/Users/me/Sets' }),
      entry('b', { reason: 'file_unreadable', name: 'b.mp3' }),
    ] },
  })
  const hint = wrapper.get('.hint').text()
  expect(hint).toContain('Your music folder is not in its place: /Users/me/Sets.')
  expect(hint).toContain('1 file cannot be read')
  expect(hint).not.toContain('not plugged in')
  expect(wrapper.text()).not.toContain('Remove from Rekordbox')
})

test('finished downloads read the missing files again one at a time, and only while they are shown', async () => {
  const waiting: Array<() => void> = []
  let slow = false
  const { wrapper, calls } = await open('missing', {
    'GET /api/missing/collection': () => (slow
      ? new Promise((resolve) => waiting.push(() => resolve({ entries: [] })))
      : { entries: [entry('lost', null)] }),
    'GET /api/smartfixes': oneFix('f'),
  })
  const reads = () => calls.filter((call) => call.path === '/api/missing/collection').length
  const finish = async () => {
    useDownloadsStore().finished += 1
    await flushPromises()
  }
  slow = true
  for (let n = 0; n < 3; n++) await finish()
  expect(reads()).toBe(2)
  waiting.shift()!()
  await flushPromises()
  expect(reads()).toBe(3) // one more for the two that ended meanwhile
  waiting.shift()!()
  await flushPromises()
  await wrapper.setProps({ check: 'metadata' })
  await flushPromises()
  await finish()
  expect(reads()).toBe(3)
})

const oneFix = (fingerprint: string, after = 'a') => ({
  fingerprint, payload: [change('a', 'title', after)], tracks: { a: { title: 'a ', artist: null } },
})
const WRITE = 'POST /api/smartfixes/execute'

test('nothing is written with Rekordbox open, nor on a list that is out of date', async () => {
  let list = oneFix('old')
  const { wrapper, calls } = await open('metadata', {
    'GET /api/smartfixes': () => list,
    [WRITE]: () => { list = oneFix('new', 'A'); return refuse(409, 'stale_snapshot') },
  })
  await press(wrapper, 'Review 1 fix')
  vi.advanceTimersByTime(500)
  useStatusStore().rbOpen = true
  await flushPromises()
  const write = () => wrapper.get('.side-panel footer .btn-primary')
  expect(write().attributes('disabled')).toBeDefined()
  useStatusStore().rbOpen = false
  await flushPromises()
  await write().trigger('click')
  await flushPromises()
  // refused: what is different, and a new agreement to give
  const panel = () => wrapper.get('.side-panel')
  expect(panel().get('[role="alert"]').text()).toContain('Nothing was written')
  expect(panel().get('li').text()).toContain('Something else would be written')
  expect(panel().find('footer').exists()).toBe(false)
  await press(wrapper, 'Review the new plan')
  expect(panel().get('li').text()).toMatch(/a\s+Title: A/)
  await write().trigger('click')
  await flushPromises()
  expect(sent(calls, '/api/smartfixes/execute').map((body) => body.fingerprint)).toEqual(['old', 'new'])
})

test.each([
  ['written', 'fixed in Rekordbox'],
  ['not written', 'The engine stopped before sending. Nothing was written.'],
])('the engine stops during a write that was %s: the list tells', async (outcome, said) => {
  let list: object = oneFix('f')
  const { wrapper } = await open('metadata', {
    'GET /api/smartfixes': () => list,
    'GET /api/status': { rekordbox_running: false },
    [WRITE]: () => {
      if (outcome === 'written') list = { fingerprint: 'g', payload: [], tracks: {} }
      throw new TypeError('connection lost')
    },
  })
  await confirm(wrapper, 'Review 1 fix')
  expect(wrapper.text()).toContain(said)
  expect(wrapper.find('.side-panel').exists()).toBe(outcome !== 'written')
})

test('after a lost answer, a list that cannot be read says nothing of the outcome', async () => {
  let down = false
  const { wrapper } = await open('metadata', {
    'GET /api/smartfixes': () => (down ? refuse(500, 'internal_error') : oneFix('f')),
    'GET /api/status': { rekordbox_running: false },
    [WRITE]: () => {
      down = true
      throw new TypeError('connection lost')
    },
  })
  await confirm(wrapper, 'Review 1 fix')
  expect(wrapper.get('.side-panel').text()).toContain('The outcome is unknown')
  expect(wrapper.text()).not.toContain('Nothing was written')
})
