/* Windowed rows for the track tables: only the rows in view exist in the DOM,
   absolutely positioned inside a wrapper sized to the virtualizer's total. */

import {
  type Range,
  type Rect,
  type Virtualizer,
  defaultRangeExtractor,
  observeElementRect,
  useVirtualizer,
} from '@tanstack/vue-virtual'
import { type ComponentPublicInstance, type Ref, computed, onActivated, onDeactivated } from 'vue'

/** The height of a one-line row, `--row` in tokens.css. */
export const ROW_HEIGHT = 44

export function useVirtualRows<T extends { id: number | string }>(
  rows: () => T[],
  bodyEl: Ref<HTMLElement | null>,
  /** Index of the row the keyboard is on: it stays in the document wherever
      the list is scrolled, so that focus is never lost and Tab finds it. */
  kept: () => number = () => -1,
) {
  const scrollElement = () => bodyEl.value?.closest<HTMLElement>('.table-body') ?? null

  // Leaving a kept-alive screen resets its scroll to 0 before onDeactivated
  // could read it. The virtualizer still holds the last offset it saw: coming
  // back lands where the user left.
  let savedScrollTop = 0
  onDeactivated(() => {
    savedScrollTop = virtualizer.value.scrollOffset ?? 0
  })
  onActivated(() => {
    const el = scrollElement()
    if (el && savedScrollTop) el.scrollTop = savedScrollTop
  })

  const virtualizer = useVirtualizer(
    computed(() => ({
      count: rows().length,
      getScrollElement: scrollElement,
      estimateSize: () => ROW_HEIGHT,
      overscan: 10,
      rangeExtractor: (range: Range) => {
        const shown = defaultRangeExtractor(range)
        const row = kept()
        if (row < 0 || row >= range.count || shown.includes(row)) return shown
        return row < shown[0] ? [row, ...shown] : [...shown, row]
      },
      // stable ids: the measurement cache and row vnodes survive silent
      // refreshes, so identical data produces zero DOM mutation
      getItemKey: (index: number) => rows()[index]?.id ?? index,
      // jsdom (tests) has no ResizeObserver and zero-size rects: a synthetic
      // viewport keeps windowing deterministic there; real measured rects
      // take over in the app (zero rects are dropped so they never clobber
      // the synthetic one).
      initialRect: { width: 800, height: 600 },
      observeElementRect: (instance: Virtualizer<HTMLElement, Element>, cb: (rect: Rect) => void) =>
        observeElementRect(instance, (rect) => {
          if (rect.height > 0) cb(rect)
        }),
    })),
  )

  /** Rendered slice: each virtual item paired with its data row. */
  const rowItems = computed(() =>
    virtualizer.value.getVirtualItems().map((item) => ({ item, row: rows()[item.index] as T })),
  )
  const totalSize = computed(() => virtualizer.value.getTotalSize())

  /** Function ref for each row: a note under a track makes it taller. Zero
      height means jsdom: keep the estimate so windowing stays put in tests. */
  function measure(el: Element | ComponentPublicInstance | null) {
    if (el instanceof Element && el.getBoundingClientRect().height > 0)
      virtualizer.value.measureElement(el)
  }

  /** Where the user is in the list: a row and how far it is from the top. An
      offset in pixels alone would be wrong once the list is filtered. */
  function place(): { id: T['id']; delta: number } | null {
    const top = virtualizer.value.scrollOffset ?? 0
    const first = virtualizer.value.getVirtualItemForOffset(top)
    const row = first && rows()[first.index]
    return row ? { id: row.id, delta: top - first.start } : null
  }
  /** Back to a place, or to a row in the middle of the list. */
  function goTo(id: T['id'], delta?: number) {
    const el = scrollElement()
    const index = rows().findIndex((row) => row.id === id)
    if (!el || index < 0) return false
    const at = virtualizer.value.measurementsCache[index]?.start ?? index * ROW_HEIGHT
    el.scrollTop = delta === undefined ? at - (el.clientHeight - ROW_HEIGHT) / 2 : at + delta
    return true
  }

  const rowStyle = (item: { start: number }) => ({ transform: `translateY(${item.start}px)` })

  return { rowItems, totalSize, measure, rowStyle, place, goTo }
}
