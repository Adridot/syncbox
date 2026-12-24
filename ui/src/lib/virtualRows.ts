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
import {
  type ComponentPublicInstance,
  type Ref,
  computed,
  inject,
  onActivated,
  onDeactivated,
  ref,
  watch,
} from 'vue'
import { matchedRouteKey, onBeforeRouteLeave } from 'vue-router'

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

  // Capture before KeepAlive detaches the element. A keyboard jump followed
  // immediately by a tab switch can precede the virtualizer's scroll event.
  let savedScrollTop = 0
  if (inject(matchedRouteKey, null)) {
    onBeforeRouteLeave(() => {
      savedScrollTop = scrollElement()?.scrollTop ?? 0
    })
  } else {
    onDeactivated(() => {
      savedScrollTop = virtualizer.value.scrollOffset ?? 0
    })
  }
  onActivated(() => {
    const el = scrollElement()
    if (el && savedScrollTop) el.scrollTop = savedScrollTop
  })

  // TanStack memoizes the window by extractor identity. A keyboard jump
  // must invalidate it even if the viewport has not scrolled yet.
  const extract = computed(() => {
    const row = kept()
    return (range: Range) => {
      const shown = defaultRangeExtractor(range)
      if (row < 0 || row >= range.count || shown.includes(row)) return shown
      return row < shown[0] ? [row, ...shown] : [...shown, row]
    }
  })
  /** how much of the list shows: what is around it can grow and take room */
  const height = ref(0)
  const virtualizer = useVirtualizer(
    computed(() => ({
      count: rows().length,
      getScrollElement: scrollElement,
      estimateSize: () => ROW_HEIGHT,
      overscan: 10,
      rangeExtractor: extract.value,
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
          height.value = rect.height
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
  /* The rows a list is born with get their ref before the list is in the
     document, with no height yet: a panel that never renders again would keep
     the estimate, and draw its taller rows over each other. */
  watch(bodyEl, (el) => el?.querySelectorAll('[data-index]').forEach(measure), { flush: 'post' })

  /** Where the user is in the list: a row and how far it is from the top. An
      offset in pixels alone would be wrong once the list is filtered. */
  function place(): { id: T['id']; delta: number } | null {
    const top = scrollElement()?.scrollTop ?? virtualizer.value.scrollOffset ?? 0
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
    const viewport = el.clientHeight - (bodyEl.value?.offsetTop ?? 0)
    el.scrollTop = delta === undefined ? at - (viewport - ROW_HEIGHT) / 2 : at + delta
    return true
  }

  const rowStyle = (item: { start: number }) => ({ transform: `translateY(${item.start}px)` })

  return { rowItems, totalSize, measure, rowStyle, place, goTo, height }
}
