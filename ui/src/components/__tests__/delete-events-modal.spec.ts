/* Deleting is what this app does the most after applying: several events at
   once, and never more than what was announced. */

import { flushPromises } from '@vue/test-utils'
import { afterEach, expect, test, vi } from 'vitest'

import { event, refuse, show, stubEngine } from '../../__tests__/engine'
import type { EventDeletePreview, EventDeleteTrackAction } from '../../api/types'
import { useStatusStore } from '../../stores/status'
import DeleteEventsModal from '../DeleteEventsModal.vue'

afterEach(() => vi.unstubAllGlobals())

const plan = (id: number, files: string[], over: Partial<EventDeletePreview> = {}) =>
  ({
    event_id: id,
    fingerprint: [['master.db', id, 2048]],
    validation: { opaque: id },
    tracks: files.map((path) => ({
      content_id: path,
      title: path,
      artist: null,
      action: 'delete_with_event' as EventDeleteTrackAction,
    })),
    expected_file_deletions: files,
    ...over,
  }) as EventDeletePreview

async function open(ids: number[], answer: (id: number, body: { plan?: unknown }) => unknown) {
  const calls = stubEngine(
    Object.fromEntries(
      ids.map((id) => [`POST /api/events/${id}/delete`, (body: object) => answer(id, body)]),
    ),
  )
  const wrapper = await show(DeleteEventsModal, {
    events: ids.map((id) => event({ id, name: `Event ${id}` })),
  })
  await flushPromises()
  const confirm = async () => {
    await wrapper.get('.btn-danger').trigger('click')
    for (let turn = 0; turn < 4; turn++) await flushPromises()
  }
  const executed = () => calls.filter((call) => call.body.dry_run === false)
  return { wrapper, confirm, executed }
}

test('what is lost, moved and kept is counted, and the plan shown is the plan run', async () => {
  const preview = plan(1, ['/s/a.flac', '/s/b.flac'])
  preview.tracks.push(
    { ...preview.tracks[0], action: 'migrate_to_collection' },
    { ...preview.tracks[0], action: 'already_permanent' },
    { ...preview.tracks[0], action: 'keep_in_place' },
  )
  const { wrapper, confirm, executed } = await open([1], () => preview)
  expect(wrapper.get('h2').text()).toBe('Delete “Event 1”?')
  const text = wrapper.get('.modal-body').text()
  expect(text).toContain('2 tracks downloaded for them and used nowhere else are deleted')
  expect(text).toContain('1 track you also tagged otherwise is kept')
  expect(text).toContain('2 tracks you already had do not move.')
  expect(wrapper.findAll('details .path').map((path) => path.text())).toEqual(['/s/a.flac', '/s/b.flac'])

  await confirm()
  expect(executed().map((call) => call.body)).toEqual([{ dry_run: false, plan: preview }])
  expect(wrapper.emitted('deleted')).toEqual([[1]])
})

test('nothing is deleted while Rekordbox is open', async () => {
  const { wrapper, confirm, executed } = await open([1], () => plan(1, []))
  useStatusStore().rbOpen = true
  await flushPromises()
  expect(wrapper.get('.btn-danger').text()).toBe('Quit Rekordbox first')
  await confirm()
  expect(executed()).toEqual([])
})

test('several events: each deletion is planned again on what the previous one left', async () => {
  let deletions = 0
  const { wrapper, confirm, executed } = await open([1, 2, 3], (id, body) => {
    if (body.plan) deletions += 1
    // the snapshot moves with each deletion: an old plan would be refused
    return plan(id, [`/s/${id}.flac`], { fingerprint: deletions })
  })
  expect(wrapper.get('h2').text()).toBe('Delete 3 events?')
  await confirm()
  expect(executed().map(({ path, body }) => [path, body.plan.fingerprint])).toEqual([
    ['/api/events/1/delete', 0],
    ['/api/events/2/delete', 1],
    ['/api/events/3/delete', 2],
  ])
  expect(wrapper.emitted('deleted')).toEqual([[3]])
})

test('it stops as soon as a file nobody announced would go', async () => {
  let deleted = false
  const { wrapper, confirm, executed } = await open([1, 2], (id, body) => {
    if (body.plan) deleted = true
    // the first event held the file: with it gone, the second one would delete it
    return plan(id, id === 2 && deleted ? ['/s/2.flac', '/s/shared.flac'] : [`/s/${id}.flac`])
  })
  await confirm()
  expect(executed()).toHaveLength(1)
  expect(wrapper.get('[role="alert"]').text()).toContain('Check the new figures, then confirm again.')
  expect(wrapper.findAll('details .path').map((path) => path.text())).toEqual(['/s/2.flac', '/s/shared.flac'])

  // shown now, so it can go
  await confirm()
  expect(executed()).toHaveLength(2)
  expect(wrapper.emitted('deleted')).toEqual([[2]])
})

test('an event that cannot go yet says why, and does not hold the others back', async () => {
  const { wrapper, confirm, executed } = await open([1, 2, 3], (id) => {
    if (id === 1) return refuse(409, 'conflict', { message: 'busy elsewhere' })
    const unresolved = [
      { id: 'x', kind: 'active_acquisition', title: 'Song', artist: null, resolution_options: [] },
    ]
    return plan(id, [], id === 2 ? { unresolved } : {})
  })
  const blocked = wrapper.findAll('.cue').map((line) => line.text())
  expect(blocked[0]).toContain('“Event 1” cannot be deleted yet. busy elsewhere')
  expect(blocked[1]).toContain('Song is still downloading.')
  expect(wrapper.get('.btn-danger').text()).toBe('Delete 1 event')

  await confirm()
  expect(executed().map((call) => call.path)).toEqual(['/api/events/3/delete'])
  // it stays open on what is left; closing it still reports what was deleted
  expect(wrapper.emitted('deleted')).toBeUndefined()
  await wrapper.get('.btn-secondary').trigger('click')
  expect(wrapper.emitted('deleted')).toEqual([[1]])
})
