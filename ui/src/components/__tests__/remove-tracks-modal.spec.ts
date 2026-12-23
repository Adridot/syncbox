/* The last thing between a click and a deleted file: the four fates must read
   differently, the figures must be the real ones, and an unresolved case must
   stop everything. */

import { flushPromises } from '@vue/test-utils'
import { afterEach, expect, test, vi } from 'vitest'

import { event, refuse, show, stubEngine } from '../../__tests__/engine'
import type { EventTrackRemovalPlan } from '../../api/types'
import { useStatusStore } from '../../stores/status'
import RemoveTracksModal from '../RemoveTracksModal.vue'

afterEach(() => vi.unstubAllGlobals())

const track = (track_id: number, title: string, action: string, more = {}) =>
  ({
    track_id,
    content_id: `c${track_id}`,
    title,
    artist: 'Artist',
    action,
    source_path: null,
    file_deleted: false,
    ...more,
  }) as EventTrackRemovalPlan['tracks'][number]

const PLAN: EventTrackRemovalPlan = {
  plan_version: 1,
  event_id: 1,
  needs_rekordbox: true,
  tracks: [
    track(1, 'Brought In', 'delete_with_event', { file_deleted: true }),
    track(2, 'Already Owned', 'already_permanent'),
    track(3, 'Outside Storage', 'keep_in_place'),
    track(4, 'Never Applied', 'never_applied', { file_deleted: true }),
  ],
  entries: ['c1', 'c2', 'c3'].map((content_id) => ({ content_id, soft_delete: content_id === 'c1' })),
  expected_file_deletions: ['/s/brought-in.flac', '/s/never-applied.flac'],
  validation: { sources: [{ path: '/s/brought-in.flac' }] },
  fingerprint: [['master.db', 42, 2048]],
}

async function open(plan: EventTrackRemovalPlan) {
  const calls = stubEngine({ 'POST /api/events/1/tracks/remove': plan })
  const wrapper = await show(RemoveTracksModal, {
    event: event({ status: 'applied' }),
    trackIds: plan.tracks.map((one) => one.track_id),
  })
  return { wrapper, calls, confirm: () => wrapper.get('.btn-danger') }
}

test('each fate has its own sentence, and what runs is what was shown', async () => {
  const { wrapper, calls, confirm } = await open(PLAN)

  expect(wrapper.get('h2').text()).toBe('Remove 4 tracks from “Summer Set”?')
  const fates = wrapper.findAll('section').map((one) => one.text())
  expect(fates).toHaveLength(3) // the two that stay in the collection go together
  expect(fates[0]).toContain('deleted from Rekordbox, its file goes to the trash')
  expect(fates[0]).toContain('Brought In')
  expect(fates[1]).toContain('Never written to Rekordbox')
  expect(fates[1]).toContain('Never Applied')
  expect(fates[2]).toContain('stay in your collection with their files and their cue points')
  expect(fates[2]).toMatch(/Already Owned.*Outside Storage/)
  expect(wrapper.findAll('details .path').map((one) => one.text())).toEqual(
    PLAN.expected_file_deletions,
  )

  await confirm().trigger('click')
  await flushPromises()
  // the plan goes back untouched, down to the parts this window does not read
  expect(calls.map((call) => call.body)).toEqual([
    { track_ids: [1, 2, 3, 4], dry_run: true },
    { track_ids: [1, 2, 3, 4], dry_run: false, plan: PLAN },
  ])
  expect(wrapper.emitted('removed')).toEqual([[4, 0]])
})

test('a track held by another tag stops the removal, and says what to do', async () => {
  const { wrapper, confirm } = await open({
    ...PLAN,
    unresolved: [
      {
        id: 'x',
        kind: 'retained_by_other_mytag',
        title: 'Brought In',
        artist: 'Artist',
        content_id: 'c1',
        retaining_mytags: ['House', 'Favorites'],
        resolution_options: ['remove_other_mytag', 'delete_event'],
      },
    ],
  })
  expect(wrapper.text()).toContain('Artist - Brought In also has other tags in Rekordbox (House, Favorites)')
  expect(wrapper.text()).toContain('Remove its other tags in Rekordbox, then try again.')
  expect(wrapper.text()).toContain('Or delete the whole event')
  expect(confirm().attributes('disabled')).toBeDefined()
})

test('Rekordbox has to be closed only when something is written to it', async () => {
  const applied = await open(PLAN)
  useStatusStore().rbOpen = true
  await flushPromises()
  expect(applied.confirm().attributes('disabled')).toBeDefined()
  expect(applied.confirm().text()).toBe('Quit Rekordbox first')

  const never = await open({ ...PLAN, needs_rekordbox: false, tracks: [PLAN.tracks[3]] })
  useStatusStore().rbOpen = true
  await flushPromises()
  expect(never.confirm().attributes('disabled')).toBeUndefined()
  expect(never.confirm().text()).toBe('Remove 1 track')
})

test('a track that shares its file with one that stays is only taken off the list', async () => {
  // the engine keeps its entry and its tag: promising to untag it would be false
  const { wrapper } = await open({
    ...PLAN,
    tracks: [track(9, 'Shared Edit', 'keep_in_place', { shared_with_kept_track: true })],
    entries: [],
  })
  expect(wrapper.text()).toContain('nothing else changes')
  expect(wrapper.text()).not.toContain('without the tag of the event')
})

test('a file used elsewhere is said to stay, and by whom', async () => {
  const shared = { shared_with_kept_track: true, used_by: ['Club Atlas'] }
  const { wrapper } = await open({
    ...PLAN,
    tracks: [
      track(1, 'Sent', 'delete_with_event', shared),
      track(2, 'Unsent', 'never_applied', shared),
      track(3, 'Only Listed', 'never_applied'),
    ],
    expected_file_deletions: [],
  })
  const fates = wrapper.findAll('section').map((one) => one.text())
  expect(fates[0]).toMatch(/No file goes to the trash.*Sent.*used by Club Atlas/)
  expect(fates[1]).toMatch(/Its file stays.*Unsent.*used by Club Atlas/)
  expect(fates[2]).toMatch(/no file moves.*Only Listed/)
  expect(wrapper.find('details').exists()).toBe(false)
})

test('a plan that is out of date is planned again, and waits for a new agreement', async () => {
  let plans = 0
  const calls = stubEngine({
    'POST /api/events/1/tracks/remove': ({ dry_run }) =>
      dry_run
        ? { ...PLAN, tracks: [track(1, plans++ ? 'Second Look' : 'First Look', 'keep_in_place')] }
        : refuse(409, 'stale_snapshot'),
  })
  const wrapper = await show(RemoveTracksModal, { event: event(), trackIds: [1] })
  await wrapper.get('.btn-danger').trigger('click')
  await flushPromises()
  expect(calls.map((call) => call.body.dry_run)).toEqual([true, false, true])
  expect(wrapper.get('[role="alert"]').text()).toContain('Nothing was removed')
  expect(wrapper.text()).toContain('Second Look')
  expect(wrapper.emitted('removed')).toBeUndefined()
})

test('a removal that was cut is checked, never sent again', async () => {
  const calls = stubEngine({
    'POST /api/events/1/tracks/remove': ({ dry_run }) =>
      dry_run ? PLAN : refuse(409, 'link_recovery_required', { message: 'link_write_interrupted' }),
  })
  const wrapper = await show(RemoveTracksModal, { event: event(), trackIds: [1] })
  await wrapper.get('.btn-danger').trigger('click')
  await flushPromises()
  expect(calls.filter((call) => call.body?.dry_run === false)).toHaveLength(1)
  expect(calls.map((call) => call.path)).toContain('/api/doctor/links/recover')
  expect(wrapper.emitted('interrupted')).toHaveLength(1)
})

test('an engine that stops while removing leaves nothing to press, and the list tells later', async () => {
  stubEngine({
    'POST /api/events/1/tracks/remove': ({ dry_run }) => {
      if (dry_run) return PLAN
      throw new TypeError('gone')
    },
  })
  const wrapper = await show(RemoveTracksModal, { event: event(), trackIds: [1] })
  const status = useStatusStore()
  status.refresh = async () => void (status.failures = 1)
  await wrapper.get('.btn-danger').trigger('click')
  await flushPromises()
  expect(wrapper.get('[role="alert"]').text()).toContain('The removal may have happened')
  expect(wrapper.findAll('.modal-foot button, footer button').map((one) => one.text())).toEqual(['Close'])
  expect(wrapper.emitted('interrupted')).toBeUndefined()
  status.failures = 0
  await flushPromises()
  expect(wrapper.emitted('interrupted')).toHaveLength(1)
})

test('a track in a playlist of the user stops the removal, and names the playlist', async () => {
  const { wrapper, confirm } = await open({
    ...PLAN,
    unresolved: [{
      id: 'x', kind: 'in_playlists', title: 'Brought In', artist: 'Artist', content_id: 'c1',
      playlists: ['Favorites'], resolution_options: ['remove_from_playlists', 'delete_event'],
    }],
  })
  expect(wrapper.text()).toContain('is also in Rekordbox playlists (Favorites)')
  expect(wrapper.text()).toContain('Take it out of these playlists in Rekordbox')
  expect(wrapper.get('[role="status"]').text()).toContain('At least one thing has to be settled first')
  expect(confirm().attributes('disabled')).toBeDefined()
})
