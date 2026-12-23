import { nextTick, onActivated, onDeactivated, onMounted, watch } from 'vue'

import { useStatusStore } from '../stores/status'

/** Load on mount, then refresh silently on every keep-alive re-entry.
    Inside <keep-alive>, activation follows mount immediately — that first
    activation is skipped so the initial load runs once. A component that shows
    up later in an active screen has none: its first return is a real one. Outside keep-alive
    (unit tests, one-off mounts) it degrades to a plain onMounted load.
    Also once an interrupted write is settled: the engine moved links. */
export function useRefreshOnReturn(load: () => void | Promise<void>): void {
  let justMounted = false
  let shown = true
  const status = useStatusStore()
  onDeactivated(() => (shown = false))
  watch(
    () => (status.recoveryPending ? 'pending' : (status.recovery?.at ?? '')),
    // back to nothing: a later write made the outcome old news, no link moved
    (now, was) => now !== 'pending' && (now || was === 'pending') && shown && void load(),
  )
  onMounted(() => {
    justMounted = true
    void nextTick(() => (justMounted = false))
    return load()
  })
  onActivated(() => {
    shown = true
    if (justMounted) {
      justMounted = false
      return
    }
    return load()
  })
}
