import { mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { beforeEach, expect, test } from 'vitest'
import { KeepAlive, defineComponent, h, nextTick, ref } from 'vue'

import { useStatusStore } from '../../stores/status'
import { useRefreshOnReturn } from '../refresh'

beforeEach(() => setActivePinia(createPinia()))

function makeChild(calls: { count: number }) {
  return defineComponent({
    name: 'Child',
    setup() {
      useRefreshOnReturn(() => {
        calls.count += 1
      })
      return () => h('div')
    },
  })
}

test('inside keep-alive: one load on mount, one silent refresh per re-entry', async () => {
  const calls = { count: 0 }
  const Child = makeChild(calls)
  const show = ref(true)
  const Parent = defineComponent({
    setup() {
      return () => h(KeepAlive, null, [show.value ? h(Child) : null])
    },
  })

  mount(Parent)
  await nextTick()
  expect(calls.count).toBe(1) // mounted + first activation dedupe to ONE load

  show.value = false
  await nextTick()
  show.value = true
  await nextTick()
  expect(calls.count).toBe(2) // re-entry refreshes (silently — no state reset)
})

test('outside keep-alive: degrades to a plain onMounted load', async () => {
  const calls = { count: 0 }
  mount(makeChild(calls))
  await nextTick()
  expect(calls.count).toBe(1)
})

test('an interrupted write that is settled moved links: what shows is read again', async () => {
  const calls = { count: 0 }
  mount(makeChild(calls))
  const status = useStatusStore()
  status.recoveryPending = true
  await nextTick()
  expect(calls.count).toBe(1)
  status.recoveryPending = false
  await nextTick()
  expect(calls.count).toBe(2)
})

test('a component that shows up late in an active screen refreshes on its first return', async () => {
  const calls = { count: 0 }
  const Child = makeChild(calls)
  const late = ref(false)
  const show = ref(true)
  const Screen = defineComponent({ setup: () => () => h('div', late.value ? [h(Child)] : []) })
  mount(defineComponent({ setup: () => () => h(KeepAlive, null, [show.value ? h(Screen) : null]) }))
  await nextTick()
  late.value = true
  await nextTick()
  await nextTick()
  expect(calls.count).toBe(1)
  show.value = false
  await nextTick()
  show.value = true
  await nextTick()
  expect(calls.count).toBe(2)
})
