import { flushPromises } from '@vue/test-utils'
import { afterEach, expect, test, vi } from 'vitest'

import { press, refuse, show, stubEngine } from '../../__tests__/engine'
import { api } from '../../api/client'
import ConsentHost from '../ConsentHost.vue'

afterEach(() => vi.unstubAllGlobals())

test('two consents asked at once are answered one after the other, none is lost', async () => {
  stubEngine({
    'POST /relink': (body) =>
      body.anlz_consent ? { relinked: true } : refuse(428, 'consent_required', { consent: 'anlz' }),
    'POST /resolve': (body) =>
      body.consent_to_permanent_delete
        ? { resolved: true }
        : refuse(428, 'consent_required', { consent: 'permanent_delete', path: '/vol/x.aiff' }),
  })
  const wrapper = await show(ConsentHost)
  const relink = api.post('/relink', {})
  const resolve = api.post('/resolve', {})
  await flushPromises()

  expect(wrapper.get('h2').text()).toBe('Cue points may move')
  const replace = wrapper.get('.modal-foot .btn-primary')
  expect(replace.attributes('disabled')).toBeDefined() // not before the box is ticked
  await wrapper.get('input[type="checkbox"]').setValue(true)
  await press(wrapper, 'Replace the file')
  await expect(relink).resolves.toEqual({ relinked: true })

  // the next one, unticked again, names the file at stake
  expect(wrapper.get('h2').text()).toBe('No trash on this disk')
  expect(wrapper.get('.path').text()).toBe('/vol/x.aiff')
  expect((wrapper.get('input').element as HTMLInputElement).checked).toBe(false)
  const refused = expect(resolve).rejects.toMatchObject({ status: 428 })
  await press(wrapper, 'Cancel')
  await refused
  expect(wrapper.find('.modal').exists()).toBe(false)
  wrapper.unmount()
})
