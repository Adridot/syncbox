import { mount } from '@vue/test-utils'
import { afterEach, expect, test, vi } from 'vitest'

import { show } from '../../__tests__/engine'
import { i18n } from '../../i18n'
import { useDownloadsStore } from '../../stores/downloads'
import { useJobsStore } from '../../stores/jobs'
import { useStatusStore } from '../../stores/status'
import MenuButton from '../MenuButton.vue'
import ModalShell from '../ModalShell.vue'
import TitleBar from '../TitleBar.vue'

afterEach(() => vi.unstubAllGlobals())

const key = (name: string, shiftKey = false) =>
  document.dispatchEvent(new KeyboardEvent('keydown', { key: name, shiftKey, cancelable: true }))

test('a sidebar menu stays inside the window and can realign on the next opening', async () => {
  const wrapper = await show(MenuButton, { label: 'More' })
  const trigger = wrapper.get('button').element
  const menu = wrapper.get<HTMLElement>('[role="menu"]').element
  function open(right: number) {
    trigger.getBoundingClientRect = () => new DOMRect(right - 28, 52, 28, 28)
    menu.getBoundingClientRect = () => new DOMRect(right - 230, 84, 230, 42)
    for (const type of ['beforetoggle', 'toggle'])
      menu.dispatchEvent(Object.assign(new Event(type), { newState: 'open' }))
  }
  open(150)
  expect(menu.style.left).toBe('8px')
  expect(menu.style.right).toBe('auto')
  open(500)
  expect(menu.style.left).toBe('auto')
  expect(menu.style.right).toBe(`${window.innerWidth - 500}px`)
  expect(menu.style.top).toBe('84px')
  wrapper.unmount()
})

test('a dialog closes on Escape and outside, never from the inside', async () => {
  const wrapper = await show(ModalShell, { title: 'Title' })
  const dialog = wrapper.get('[role="dialog"]')
  expect(wrapper.get(`#${dialog.attributes('aria-labelledby')}`).text()).toBe('Title')

  await dialog.trigger('mousedown')
  expect(wrapper.emitted('close')).toBeUndefined()
  await wrapper.get('.backdrop').trigger('mousedown')
  expect(wrapper.emitted('close')).toHaveLength(1)
  key('Escape')
  expect(wrapper.emitted('close')).toHaveLength(2)

  // its request is on the way: it stays, to tell how it ended
  await wrapper.setProps({ busy: true })
  key('Escape')
  await wrapper.get('.backdrop').trigger('mousedown')
  expect(wrapper.emitted('close')).toHaveLength(2)
  wrapper.unmount()
})

test('the bar says one thing at a time: a job, then Rekordbox, then Spotify', async () => {
  const wrapper = await show(TitleBar)
  const status = useStatusStore()
  const jobs = useJobsStore()
  const downloads = useDownloadsStore()
  const says = async () => {
    await wrapper.vm.$nextTick()
    return wrapper.get('.state').text()
  }

  // nothing is claimed before the engine has answered
  expect(await says()).toBe('')
  status.loaded = true
  expect(await says()).toBe('Connect Spotify')
  status.rbOpen = true
  expect(await says()).toBe('Rekordbox is open')
  downloads.$patch({ done: 3, total: 12 })
  expect(await says()).toBe('Downloading, 3 of 12')
  expect(wrapper.get('progress').attributes('value')).toBe('25')
  jobs.active['events.apply'] = { job: 'j', kind: 'events.apply', done: 37, total: 100, pct: 37 }
  expect(await says()).toBe('Writing the event to Rekordbox')
  expect(wrapper.get('progress').attributes('value')).toBe('37')

  downloads.$reset()
  jobs.$reset()
  status.$patch({ rbOpen: false, spotifyConnected: true })
  expect(await says()).toBe('')
  wrapper.unmount()
})

test('while every button waits, the keyboard stays in the dialog and Escape still answers', async () => {
  const wrapper = mount(ModalShell, {
    props: { title: 'Title' },
    slots: { foot: '<button disabled>Wait</button>' },
    global: { plugins: [i18n], stubs: { teleport: true } },
    attachTo: document.body,
  })
  const behind = document.body.appendChild(document.createElement('button'))
  const tab = new KeyboardEvent('keydown', { key: 'Tab', cancelable: true })
  ;(document.activeElement as HTMLElement).blur() // its button has just been disabled
  document.dispatchEvent(tab)
  expect(tab.defaultPrevented).toBe(true)
  expect(document.activeElement).toBe(wrapper.get('[role="dialog"]').element)
  key('Escape')
  expect(wrapper.emitted('close')).toHaveLength(1)
  behind.remove()
  wrapper.unmount()
})
