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
    needs_rekordbox: true,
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
    {
      ...preview.tracks[0],
      action: 'migrate_to_collection',
      retaining_mytags: ['House'],
      playlists: ['Favorites'],
      used_by: ['Club Atlas'],
    },
    { ...preview.tracks[0], action: 'already_permanent' },
    { ...preview.tracks[0], action: 'keep_in_place' },
  )
  const { wrapper, confirm, executed } = await open([1], () => preview)
  expect(wrapper.get('h2').text()).toBe('Delete “Event 1”?')
  const text = wrapper.get('.modal-body').text()
  expect(text).toContain('2 tracks added by Syncbox and used nowhere else are deleted')
  expect(text).toContain('1 track used elsewhere too is kept')
  expect(text).toMatch(/\(used by House, Favorites, Club Atlas\)/)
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
  expect(blocked[0]).toContain('“Event 1” cannot be deleted yet. Syncbox could not do it: the list changed')
  expect(blocked[1]).toContain('Song is still downloading.')
  expect(wrapper.get('.btn-danger').text()).toBe('Delete 1 event')

  await confirm()
  expect(executed().map((call) => call.path)).toEqual(['/api/events/3/delete'])
  // it stays open on what is left; closing it still reports what was deleted
  expect(wrapper.emitted('deleted')).toBeUndefined()
  await wrapper.get('.btn-secondary').trigger('click')
  expect(wrapper.emitted('deleted')).toEqual([[1]])
})

test('a deletion that was cut says only the folder is left, and ends there', async () => {
  const { wrapper, confirm, executed } = await open([1], () =>
    plan(1, ['/s/a.flac'], { resume: 'cleanup' }),
  )
  expect(wrapper.get('h2').text()).toBe('Finish deleting “Event 1”?')
  const text = wrapper.get('.modal-body').text()
  expect(text).toContain('Rekordbox is already up to date for “Event 1” and will not be changed.')
  expect(text).not.toContain('leaves Rekordbox')
  expect(text).not.toContain('backs up')
  expect(wrapper.get('.btn-danger').text()).toBe('Finish the cleanup')
  await confirm()
  expect(executed()).toHaveLength(1)
})

test('what was written although the cleanup failed is not said to be undone', async () => {
  let sent = false
  const { wrapper, confirm } = await open([1], (_, body) => {
    if (body.plan) return (sent = true) && refuse(428, 'consent_required')
    return plan(1, ['/s/a.flac'], sent ? { resume: 'cleanup' } : {})
  })
  await confirm()
  expect(wrapper.get('[role="alert"]').text()).toContain('Only this cleanup is left')
  expect(wrapper.get('.btn-danger').text()).toBe('Finish the cleanup')
})

test('the other files of the folder are counted apart from those of the tracks', async () => {
  const preview = plan(1, ['/s/a.flac', '/s/loose.flac', '/s/moved.flac'])
  preview.tracks = [
    { ...preview.tracks[0], source_path: '/s/a.flac' },
    { ...preview.tracks[2], source_path: '/s/moved.flac', action: 'migrate_to_collection' },
  ]
  const { wrapper } = await open([1], () => preview)
  expect(wrapper.get('.modal-body').text()).toContain('1 other file of the folder goes to the trash too')
  // the moved one is in the collection by then
  expect(wrapper.findAll('details .path').map((path) => path.text())).toEqual(['/s/a.flac', '/s/loose.flac'])
})

test('an engine that stops while deleting leaves nothing claimed, and nothing to press', async () => {
  const { wrapper, confirm } = await open([1], (_, body) => {
    if (body.plan) throw new TypeError('gone')
    return plan(1, ['/s/a.flac'])
  })
  const status = useStatusStore()
  status.refresh = async () => void (status.failures = 1)
  await confirm()
  expect(wrapper.get('.modal-body').text()).toMatch(/^Syncbox has stopped answering/)
  expect(wrapper.find('.btn-danger').exists()).toBe(false)
  expect(wrapper.emitted('close')).toBeUndefined()
  status.failures = 0
  await flushPromises()
  expect(wrapper.emitted('close')).toHaveLength(1) // the list is read again, and tells
})

test('it stops when a track announced as kept would now be deleted, whatever the order', async () => {
  // Riviera is kept for Event 1: once that one is gone, nothing holds it any
  // more. The files of the folder are the same, only its fate changes.
  let deleted = false
  const { wrapper, confirm, executed } = await open([1, 2], (id, body) => {
    if (body.plan) deleted = true
    const preview = plan(id, id === 2 ? ['/s/riviera.wav'] : [])
    preview.tracks = preview.tracks.map((one) => ({
      ...one,
      source_path: '/s/riviera.wav',
      action: deleted ? 'delete_with_event' : 'migrate_to_collection',
      used_by: deleted ? [] : ['Event 1'],
    }))
    return preview
  })
  expect(wrapper.get('.modal-body').text()).toContain('1 track used elsewhere too is kept')
  await confirm()
  expect(executed().map((call) => call.path)).toEqual(['/api/events/1/delete'])
  expect(wrapper.get('[role="alert"]').text()).toContain('Check the new figures, then confirm again.')
  expect(wrapper.get('.modal-body').text()).toContain('1 track added by Syncbox and used nowhere else is deleted')
  await confirm()
  expect(executed()).toHaveLength(2)
})

test('it stops too when only the entry of a track would go, its file being elsewhere', async () => {
  let deleted = false
  const { confirm, executed } = await open([1, 2], (id, body) => {
    if (body.plan) deleted = true
    const preview = plan(id, ['/s/a.wav'])
    preview.expected_file_deletions = []
    preview.tracks[0].action = deleted || id === 1 ? 'delete_with_event' : 'keep_in_place'
    return preview
  })
  await confirm()
  expect(executed()).toHaveLength(1)
})

test('what stays in the folder of a cut deletion is named, with its reason', async () => {
  const { wrapper, confirm, executed } = await open([1, 2], (id) =>
    id === 1
      ? plan(1, ['/s/a.flac', '/s/b.flac'], {
          resume: 'cleanup',
          left: {
            trash: ['/s/a.flac'],
            keep: [
              { path: '/s/b.flac', reason: 'used', used_by: ['Club Atlas'] },
              { path: '/s/mine.wav', reason: 'added', used_by: [] },
            ],
          },
        })
      : plan(2, ['/s/loose.flac'], { tracks: [] }),
  )
  const text = wrapper.get('.modal-body').text()
  expect(text).toContain('2 files stay in this folder')
  expect(text).toMatch(/b\.flac\s*\(used by Club Atlas\)/)
  expect(text).toMatch(/mine\.wav\s*\(added since\)/)
  // the event that is only cleaned does not hide what the other one loses
  expect(text).toContain('1 other file of the folder goes to the trash too')
  expect(wrapper.findAll('details .path').map((path) => path.text())).toEqual(['/s/a.flac', '/s/loose.flac'])
  await confirm()
  expect(executed()).toHaveLength(2)
})

test('an event never sent is not said to leave Rekordbox, nor to be backed up', async () => {
  const { wrapper } = await open([1], () => plan(1, ['/s/a.flac'], { tracks: [], needs_rekordbox: false }))
  const text = wrapper.get('.modal-body').text()
  expect(text).toContain('Never sent to Rekordbox: the event only leaves Syncbox.')
  expect(text).not.toContain('backs up')
  expect(text).not.toContain('leaves Rekordbox')
  // read out once the check ends, from a place that was there before
  expect(wrapper.get('[role="status"]').text()).toContain('Check complete')
})

test('Rekordbox open only holds back what it knows about', async () => {
  for (const needs of [false, true]) {
    const { wrapper } = await open([1], () => plan(1, [], { needs_rekordbox: needs }))
    useStatusStore().rbOpen = true
    await flushPromises()
    expect(wrapper.get('.btn-danger').attributes('disabled') !== undefined, `${needs}`).toBe(needs)
  }
})

test('part of a batch is deleted: it is said, and nothing is left to press', async () => {
  const { wrapper, confirm } = await open([1, 2], (id) =>
    plan(id, [], id === 2 ? ({ unresolved: [{ kind: 'active_acquisition', title: 'Ondes' }] } as object) : {}),
  )
  await confirm()
  expect(wrapper.get('[role="status"]').text()).toBe('1 event deleted.')
  expect(wrapper.find('.btn-danger').exists()).toBe(false)
  expect(wrapper.get('.modal-body').text()).toContain('Ondes')
})
