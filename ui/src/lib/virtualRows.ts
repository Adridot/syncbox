/* Windowed rows for the track tables: only the rows in view exist in the DOM,
   absolutely positioned inside a wrapper sized to the virtualizer's total. */

import {
  type Rect,
  type Virtualizer,
  observeElementRect,
  useVirtualizer,
} from '@tanstack/vue-virtual'
import { type ComponentPublicInstance, type Ref, computed, onActivated, onDeactivated } from 'vue'

/** The height of a one-line row, `--row` in tokens.css. */
const ROW_HEIGHT = 34

export function useVirtualRows<T extends { id: number | string }>(
  rows: () => T[],
  bodyEl: Ref<HTMLElement | null>,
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

  const rowStyle = (item: { start: number }) => ({ transform: `translateY(${item.start}px)` })

  return { rowItems, totalSize, measure, rowStyle }
}
