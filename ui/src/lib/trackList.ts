/* A list of tracks and the panel beside it, from the keyboard: where it is,
   where it goes when a button or a panel leaves, and what is out of view. Each
   screen keeps its own keys on a row, its ticks and its panels. */

import {
  type Ref, computed, nextTick, onActivated, onBeforeUnmount, onDeactivated, onMounted, ref, useTemplateRef,
} from 'vue'

import { useVirtualRows } from './virtualRows'

export function useTrackList<Row extends { id: number }>(visible: () => Row[], query: Ref<string>) {
  const stage = ref<HTMLElement | null>(null)
  const search = useTemplateRef<HTMLInputElement>('search')
  const body = ref<HTMLElement | null>(null)
  const activeId = ref<number | null>(null)
  /** The row that Tab reaches: the active one, or the first when it is hidden. */
  const reach = computed(() => Math.max(0, visible().findIndex((row) => row.id === activeId.value)))
  const list = useVirtualRows(visible, body, () => reach.value)

  const lineOf = (id: number) => stage.value?.querySelector<HTMLElement>(`[data-id="${id}"]`)
  async function focusRow() {
    await nextTick()
    const row = visible()[reach.value]
    if (!row) return search.value?.focus()
    lineOf(row.id)?.focus()
  }
  async function focusPanel() {
    await nextTick()
    stage.value?.querySelector<HTMLElement>('.side-panel')?.focus({ preventScroll: true })
  }
  /** Into the panel just opened for a row, which only moves if it is hidden. */
  async function enterPanel(id: number) {
    await focusPanel()
    const bounds = body.value?.parentElement?.getBoundingClientRect()
    const rect = lineOf(id)?.getBoundingClientRect()
    const header = body.value?.previousElementSibling?.getBoundingClientRect()
    if (bounds && (!rect || rect.top < (header?.bottom ?? bounds.top) || rect.bottom > bounds.bottom))
      list.goTo(id)
  }
  /** For a button that goes away with what it settles: the keyboard goes back
      to the list instead of being lost. Without the keyboard, nothing moves. */
  async function keepFocus(action: () => unknown) {
    const from = document.activeElement
    await action()
    await nextTick()
    if (from !== document.body && document.activeElement === document.body && stage.value?.isConnected)
      await focusRow()
  }

  function onSearchKey(event: KeyboardEvent) {
    if (event.key === 'Escape' && query.value) query.value = ''
    else if (['Escape', 'Enter', 'ArrowDown'].includes(event.key)) void focusRow()
    else return
    event.preventDefault()
  }
  function onFind(event: KeyboardEvent) {
    if (!(event.metaKey || event.ctrlKey) || event.key.toLowerCase() !== 'f') return
    // a dialog is answered or closed first
    if (document.querySelector('[aria-modal="true"]')) return
    event.preventDefault()
    search.value?.focus()
    search.value?.select()
  }
  const listen = () => window.addEventListener('keydown', onFind)
  const unlisten = () => window.removeEventListener('keydown', onFind)
  onMounted(listen)
  onActivated(listen)
  onDeactivated(unlisten)
  onBeforeUnmount(unlisten)

  // what a button takes although the filter or the search hides it
  const seen = computed(() => new Set(visible().map((row) => row.id)))
  const isHidden = (row: { id: number }) => !seen.value.has(row.id)
  const hiddenOf = (batch: Array<{ id: number }>) => batch.filter(isHidden).length

  return {
    stage, body, activeId, reach, list,
    focusRow, focusPanel, enterPanel, keepFocus, onSearchKey, isHidden, hiddenOf,
  }
}
