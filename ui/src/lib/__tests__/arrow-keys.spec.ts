import { mount } from '@vue/test-utils'
import { expect, test } from 'vitest'
import { defineComponent, nextTick, ref } from 'vue'

import { vArrowKeys } from '../arrowKeys'

test('a list on the left is one stop for Tab, on the open item, and arrows move in it', async () => {
  const names = ref(['a', 'b', 'c', 'd'])
  const open = ref('b')
  const wrapper = mount(
    defineComponent({
      directives: { arrowKeys: vArrowKeys },
      setup: () => ({ names, open }),
      template: `<ul v-arrow-keys><li v-for="name in names" :key="name">
        <button class="split-item" :id="name" :disabled="name === 'c'" :aria-current="name === open">{{ name }}</button>
      </li></ul>`,
    }),
    { attachTo: document.body },
  )
  const stops = () => wrapper.findAll<HTMLElement>('button:not(:disabled)').filter(({ element }) => element.tabIndex === 0).map((one) => one.text())
  const at = () => document.activeElement?.id
  const key = (name: string, more = {}) => {
    const event = new KeyboardEvent('keydown', { key: name, bubbles: true, cancelable: true, ...more })
    document.activeElement!.dispatchEvent(event)
    return event.defaultPrevented
  }
  expect(stops()).toEqual(['b'])
  wrapper.get<HTMLElement>('#b').element.focus()
  expect(key('ArrowDown')).toBe(true)
  expect(at()).toBe('d') // past the one that cannot be opened now
  expect(stops()).toEqual(['d'])
  key('ArrowDown')
  expect(at()).toBe('d') // the end holds
  key('ArrowUp')
  expect(at()).toBe('b')
  key('Home')
  expect(at()).toBe('a')
  key('ArrowUp')
  expect(at()).toBe('a')
  key('End')
  expect(at()).toBe('d')
  key('Home')
  expect(key('ArrowDown', { metaKey: true })).toBe(false)
  // leaving goes back to the open one, that may have changed or gone
  ;(document.activeElement as HTMLElement).blur()
  expect(stops()).toEqual(['b'])
  open.value = 'd'
  await nextTick()
  expect(stops()).toEqual(['d'])
  names.value = ['a', 'c']
  await nextTick()
  expect(stops()).toEqual(['a'])
  wrapper.unmount()
})
