/* The lists on the left can be long: Tab reaches them in one press, on the open
   item, and the arrows go from one to the next. Moving opens nothing, Return
   does. The attributes are set here, on what is drawn: the lists only say
   which of their buttons is the open one. */

import type { Directive } from 'vue'

const itemsOf = (list: HTMLElement) => [
  ...list.querySelectorAll<HTMLElement>('button.split-item:not(:disabled)'),
]

function setStop(list: HTMLElement) {
  const items = itemsOf(list)
  const stop =
    items.find((item) => item === document.activeElement) ??
    items.find((item) => item.getAttribute('aria-current') === 'true') ??
    items[0]
  for (const item of items) item.tabIndex = item === stop ? 0 : -1
}

function onKey(event: KeyboardEvent) {
  if (event.metaKey || event.ctrlKey || event.altKey) return
  const items = itemsOf(event.currentTarget as HTMLElement)
  const at = items.indexOf(event.target as HTMLElement)
  if (at < 0) return
  const to = { ArrowDown: at + 1, ArrowUp: at - 1, Home: 0, End: items.length - 1 }[event.key]
  if (to === undefined) return
  event.preventDefault() // the list would scroll as well
  items[to]?.focus()
}

export const vArrowKeys: Directive<HTMLElement> = {
  mounted(list) {
    setStop(list)
    list.addEventListener('keydown', onKey)
    list.addEventListener('focusin', () => setStop(list))
    list.addEventListener('focusout', () => setStop(list)) // back to the open one
  },
  updated: setStop,
}
