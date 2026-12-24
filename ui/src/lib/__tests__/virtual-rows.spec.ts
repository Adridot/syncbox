import { mount } from '@vue/test-utils'
import { afterEach, expect, test, vi } from 'vitest'
import { defineComponent, ref } from 'vue'

import { useVirtualRows } from '../virtualRows'

afterEach(() => vi.restoreAllMocks())

test('a list drawn once gets the real height of its rows, not the estimate', async () => {
  // as in a browser: no size before the list is in the document
  vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(function (this: HTMLElement) {
    return { height: this.isConnected ? 70 : 0 } as DOMRect
  })
  vi.spyOn(HTMLElement.prototype, 'offsetHeight', 'get').mockReturnValue(70)
  const wrapper = mount(
    defineComponent({
      setup() {
        const body = ref<HTMLElement | null>(null)
        const rows = [{ id: 1 }, { id: 2 }]
        return { body, ...useVirtualRows(() => rows, body) }
      },
      template: `<div class="table-body"><ul ref="body">
        <li v-for="{ item, row } in rowItems" :key="row.id" :ref="measure" :data-index="item.index" :style="rowStyle(item)" />
      </ul></div>`,
    }),
    { attachTo: document.body },
  )
  await vi.waitFor(() =>
    expect(wrapper.findAll('li')[1].attributes('style')).toContain('translateY(70px)'))
  wrapper.unmount()
})
