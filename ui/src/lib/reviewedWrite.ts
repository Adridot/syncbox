/* A write to Rekordbox that was read first. A download or a rematch can finish
   while the review is open, including between the click and the engine taking
   its lock: the difference is shown, and a new plan needs a new agreement. */

import { type Ref, computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'

import { ApiError, NetworkError } from '../api/client'
import type { ReviewedTrack } from '../api/types'
import { useStatusStore } from '../stores/status'
import { describeError } from './errors'

export function reviewedTrack(track: ReviewedTrack): ReviewedTrack {
  const { id, status, content_id, staging_file_path, review_identity } = track
  return { id, status, content_id, staging_file_path, review_identity }
}

export function recordingChanged(before: ReviewedTrack, now: ReviewedTrack): boolean {
  return before.status !== now.status || before.content_id !== now.content_id ||
    before.staging_file_path !== now.staging_file_path || before.review_identity !== now.review_identity
}

/* The button that writes comes under the pointer that asked for the review: the
   second click of a double click must not reach it.
   ponytail: the default delay of macOS, longer if someone set theirs slower */
const DOUBLE_CLICK_MS = 500
/** `shown`: what brings the button back under the pointer, and guards it anew */
export function useDoubleClickGuard(shown: () => unknown = () => null): Ref<boolean> {
  const ready = ref(false)
  watch(
    shown,
    (_now, _was, onCleanup) => {
      ready.value = false
      const timer = setTimeout(() => (ready.value = true), DOUBLE_CLICK_MS)
      onCleanup(() => clearTimeout(timer))
    },
    { immediate: true },
  )
  return ready
}

export function useReviewedWrite<Plan extends { review: object }>(options: {
  /** the plan as it stands now; of `agreed`, what became of it alone */
  freeze: (agreed?: Plan) => Plan
  /** reads the list again: what the engine refused then shows in `freeze`.
      False when it could not be read. */
  reload: () => Promise<boolean>
  /** sends the plan, and says how it went */
  send: (plan: Plan) => Promise<void>
  /** the answer was lost and the list read again: says what was written, or
      returns false when nothing was, null when the list cannot tell */
  found: (plan: Plan) => boolean | null
  close: () => void
}) {
  const { t } = useI18n()
  const status = useStatusStore()
  const plan = ref(options.freeze()) as Ref<Plan>
  const busy = ref(false)
  /** on its way: whatever moves here meanwhile, nobody can say it was not written */
  const sending = ref(false)
  const error = ref('')
  /** the write was accepted: what the list becomes is no change of plan */
  const over = ref(false)
  /** stale: the engine refused the plan. lost: it did not answer, the write may
      have happened. unsent: it is back, and nothing had left */
  const refused = ref<'stale' | 'lost' | 'unsent' | null>(null)
  const changed = computed(
    () =>
      !over.value &&
      (refused.value !== null ||
        (!sending.value &&
          JSON.stringify(options.freeze(plan.value).review) !== JSON.stringify(plan.value.review))),
  )

  async function review() {
    busy.value = true
    error.value = ''
    if (refused.value === 'lost') {
      await status.refresh()
      if (!(await settle())) error.value = t('apply.unread')
    } else if (await options.reload()) {
      plan.value = options.freeze()
      refused.value = null
    } else error.value = t('apply.unread') // the old rows cannot make a new plan
    busy.value = false
  }

  /** the interrupted write already known before this one left */
  let known: string | null | undefined
  function diagnose() {
    status.diagnosing = true
    options.close()
  }
  /** Only the answer was lost: the engine writes all or nothing, and once back
      it knows how it ended. False as long as it cannot tell. */
  async function settle(): Promise<boolean> {
    if (status.failures || !(await options.reload())) return false
    if (status.recoveryPending || (status.recovery && status.recovery.at !== known)) diagnose()
    else {
      const written = options.found(plan.value)
      if (written === null) return false
      if (written) over.value = true
      else refused.value = 'unsent'
    }
    return true
  }
  watch(
    () => status.failures,
    (failures) => failures || busy.value || refused.value !== 'lost' || void review(),
  )

  async function apply() {
    if (busy.value || over.value || status.rbOpen || status.recoveryPending || changed.value) return
    busy.value = sending.value = true
    error.value = ''
    known = status.recovery?.at
    try {
      await options.send(plan.value)
      over.value = true
      status.acknowledge()
    } catch (cause) {
      if (cause instanceof ApiError && cause.code === 'link_recovery_required') {
        // often provable at once; the diagnosis says how it ended either way
        await status.verify().catch(() => {})
        await options.reload()
        diagnose()
      } else if (cause instanceof NetworkError) {
        refused.value = 'lost'
        await status.refresh()
        await settle()
      } else if (cause instanceof ApiError && cause.code === 'stale_snapshot') {
        refused.value = 'stale'
        await options.reload()
      } else error.value = describeError(cause)
    } finally {
      busy.value = sending.value = false
    }
  }

  /** why the plan does not hold, in words */
  const message = computed(() =>
    t(!refused.value || refused.value === 'stale' ? 'plan.stale' : `apply.${refused.value}`),
  )
  return { plan, busy, error, over, refused, changed, message, review, apply }
}
