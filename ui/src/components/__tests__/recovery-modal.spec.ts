import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, expect, test, vi } from 'vitest'
import { nextTick } from 'vue'

import { button, press, refuse, show, stubEngine } from '../../__tests__/engine'
import { useStatusStore } from '../../stores/status'
import ModalShell from '../ModalShell.vue'
import RecoveryModal from '../RecoveryModal.vue'

afterEach(() => vi.unstubAllGlobals())

const recovery = (over: object = {}) => ({
  state: 'blocked', reason: 'collection_changed', kind: 'event', at: '2026-12-22 21:00:00',
  event_id: 1, name: 'Maud & Léo', tracks: 2, track_ids: [1, 2], titles: ['Mirage', 'Riviera'], ...over,
}) as never
const found = { title: 'T', artist: 'A', file: 't.wav', duration_ms: 1000, file_missing: false }
const row = (id: string, over: object = {}) =>
  ({ id, title: `Track ${id}`, artist: 'A', duration_ms: 1000, state: 'applied', found, ...over })
const open = (over: object = {}) =>
  show(RecoveryModal, {}, () => useStatusStore().$patch({ recoveryPending: true, recovery: recovery(over) }))
const checked = (wrapper: Awaited<ReturnType<typeof open>>) =>
  wrapper.findAll<HTMLInputElement>('[type="radio"]').map((one) => one.element.checked)

test('answers stay for what is the same, when going back and when something moved', async () => {
  let rows = [row('1'), row('2')]
  stubEngine({
    'GET /api/status': () => ({ link_recovery_pending: true, link_recovery: recovery() }),
    'GET /api/doctor/links/review': () => ({ kind: 'event', keeper: null, token: 't', rows }),
    'POST /api/doctor/links/accept': () => {
      rows = [row('1'), row('2', { found: { ...found, title: 'Another' } })]
      return refuse(409, 'stale_snapshot')
    },
  })
  const wrapper = await open()
  await press(wrapper, 'Look at them one by one')
  await wrapper.findAll('[type="radio"]')[0].setValue(true)
  await press(wrapper, 'Back')
  await press(wrapper, 'Look at them one by one')
  expect(checked(wrapper)).toEqual([true, false, false, false])
  await wrapper.findAll('[type="radio"]')[2].setValue(true)
  useStatusStore().rbOpen = true // it can be looked at, not accepted
  await nextTick()
  expect(button(wrapper, 'Quit Rekordbox')!.attributes('disabled')).toBeDefined()
  useStatusStore().rbOpen = false
  await nextTick()
  await press(wrapper, 'Accept this state')
  expect(checked(wrapper)).toEqual([true, false, false, false]) // the second one is another track now
  wrapper.unmount()
})

test('the manual way is offered when it can help, and the outcome is worded for what it was', async () => {
  stubEngine({
    'GET /api/doctor/links/review': {
      kind: 'duplicate', keeper: found, token: 't',
      rows: [row('1', { title: null }), row('2', { title: null, state: 'present' })],
    },
  })
  const manual = async (reason: string) => {
    const wrapper = await open({ reason })
    const offered = Boolean(button(wrapper, 'Look at them one by one'))
    wrapper.unmount()
    return offered
  }
  expect(await manual('audio_unavailable')).toBe(true)
  expect(await manual('unreadable')).toBe(false)
  expect(await manual('rekordbox_open')).toBe(false)

  const wrapper = await open({ kind: 'duplicate' })
  await press(wrapper, 'Look at them one by one')
  for (const text of ['Copy kept', 'Replaced', 'Leave it as it is', 'Still in Rekordbox'])
    expect(wrapper.text()).toContain(text)
  useStatusStore().$patch({ recoveryPending: false, recovery: recovery({ state: 'uncommitted', reason: null }) })
  await press(wrapper, 'Back')
  expect(wrapper.text()).toContain('Rekordbox received nothing')
  wrapper.unmount()
})

test('the keyboard stays in the dialog when its content is replaced, or its button disabled', async () => {
  const outside = document.body.appendChild(document.createElement('button'))
  const wrapper = mount(
    {
      components: { ModalShell },
      data: () => ({ step: 1, busy: false }),
      template: `<ModalShell title="T"><button v-if="step === 1" id="one">1</button><button v-else id="two">2</button>
        <template #foot><button id="end" :disabled="busy">End</button></template></ModalShell>`,
    },
    { attachTo: document.body },
  )
  await flushPromises()
  const at = (id: string) => document.querySelector<HTMLElement>(id)!
  at('#one').focus()
  await wrapper.setData({ step: 2 })
  expect(document.activeElement).toBe(at('.modal'))
  ;(document.activeElement as HTMLElement).blur()
  document.body.dispatchEvent(new KeyboardEvent('keydown', { key: 'Tab', bubbles: true }))
  expect(document.activeElement).toBe(at('#two'))
  wrapper.unmount()
  outside.remove()
})

test('files are said to be left in the folder only when a removal really took place', async () => {
  const wrapper = await open({ kind: 'removal' })
  const says = async (over: object) => {
    useStatusStore().$patch({ recoveryPending: false, recovery: recovery({ kind: 'removal', reason: null, ...over }) })
    await nextTick()
    return wrapper.text().includes('it stayed in the folder of the event')
  }
  expect(await says({ state: 'repaired' })).toBe(true)
  expect(await says({ state: 'uncommitted' })).toBe(false)
  expect(await says({ state: 'accepted', kept: 0, left: 2 })).toBe(false)
  expect(await says({ state: 'accepted', kept: 1, left: 1 })).toBe(true)
  expect(await says({ kind: 'event', state: 'repaired' })).toBe(false)
  wrapper.unmount()
})
