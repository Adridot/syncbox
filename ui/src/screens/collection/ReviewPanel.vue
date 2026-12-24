<script setup lang="ts" generic="Plan extends CheckPlan">
// The last look before a check of the collection writes, beside its list. It
// closes once written: the notice above the list says how it went.
import { computed, nextTick, onMounted, useTemplateRef, watch } from 'vue'
import { useI18n } from 'vue-i18n'

import PlannedTracks from '../../components/PlannedTracks.vue'
import RefusedPlan from '../../components/RefusedPlan.vue'
import SidePanel from '../../components/SidePanel.vue'
import type { Check, CheckPlan } from '../../lib/check'
import { useDoubleClickGuard, useReviewedWrite } from '../../lib/reviewedWrite'
import { useStatusStore } from '../../stores/status'

const props = defineProps<{
  check: Check
  title: string
  /** what would be written, as the list stands now */
  freeze: () => Plan
  send: (review: Plan['review']) => Promise<unknown>
  confirm: (plan: Plan) => string
  /** the sentence that says what was done */
  done: (plan: Plan) => string
  /** what does not change */
  note: string
}>()
const emit = defineEmits<{ close: [] }>()
defineSlots<{ default?(props: { plan: Plan }): unknown }>()
const { t } = useI18n()
const status = useStatusStore()
/** false as long as a double click could still reach the button */
const armed = useDoubleClickGuard()

const { plan, busy, error, over, refused, changed, message, review, apply } = useReviewedWrite<Plan>({
  freeze: props.freeze,
  reload: props.check.load,
  async send({ review: agreed }) {
    await props.send(agreed)
  },
  // the engine writes all or nothing, and what is written leaves the list
  found({ lines }) {
    const now = new Set(props.freeze().lines.map(({ id }) => id))
    return !lines.some(({ id }) => now.has(id))
  },
  close,
})
const writing = computed(() => busy.value && !refused.value)
watch(writing, (now) => over.value || (props.check.busy = now))
watch(over, async () => {
  const agreed = plan.value
  emit('close')
  await props.check.run(async () => props.done(agreed))
  void refocus()
})

const differences = computed(() => {
  if (!changed.value) return []
  const planned = new Map(plan.value.lines.map((line) => [line.id, line]))
  const now = new Map(props.freeze().lines.map((line) => [line.id, line]))
  return [...new Map([...planned, ...now]).values()].flatMap(({ id, name }) => {
    const why = !now.has(id) ? 'gone' : !planned.has(id) ? 'added'
      : now.get(id)?.effect !== planned.get(id)?.effect ? 'other' : ''
    return why ? [{ key: id, name: name || t('track.untitled'), why: t(`collection.review.${why}`) }] : []
  })
})

// The keyboard follows: into the panel, then back to where it was opened from.
const panel = useTemplateRef('panel')
const focusPanel = () => panel.value?.$el.focus({ preventScroll: true })
const opener = document.activeElement as HTMLButtonElement | null
let list: HTMLElement | null | undefined
onMounted(() => {
  list = (panel.value?.$el as HTMLElement).parentElement?.querySelector<HTMLElement>('.split-detail')
  focusPanel()
})
watch([plan, refused], () => document.activeElement === document.body && focusPanel(), { flush: 'post' })
async function refocus() {
  await nextTick()
  if (document.activeElement !== document.body) return
  opener?.focus()
  if (document.activeElement === document.body) list?.focus({ preventScroll: true })
}
function close() {
  props.check.busy = false // the watch above cannot do it once the panel is gone
  emit('close')
  void refocus()
}
</script>

<template>
  <SidePanel ref="panel" :title="title" :busy="writing" @close="close">
    <RefusedPlan
      v-if="changed"
      :message="message"
      :differences="differences"
      :lost="refused === 'lost'"
      :busy="busy"
      @again="review"
    />
    <p v-else-if="!plan.lines.length" class="cue" role="status">{{ t('collection.review.nothing') }}</p>
    <p v-else-if="plan.blocked" class="cue" role="alert">{{ plan.blocked }}</p>
    <template v-else>
      <slot :plan="plan">
        <PlannedTracks v-slot="{ row }" :rows="plan.lines">
          <span class="what">
            {{ row.name || t('track.untitled') }}
            <span class="effect dim">{{ row.effect }}</span>
          </span>
        </PlannedTracks>
      </slot>
      <p class="dim">{{ note }} {{ t('apply.backup') }}</p>
    </template>
    <p v-if="error" class="field-error" role="alert">{{ error }}</p>

    <template v-if="!changed && plan.lines.length && !plan.blocked" #foot>
      <button
        class="btn-primary"
        :disabled="!armed || busy || status.rbOpen || status.recoveryPending"
        @click="armed && apply()"
      >
        {{ status.rbOpen ? t('status.closeFirst') : busy ? t('apply.busy') : confirm(plan) }}
      </button>
    </template>
  </SidePanel>
</template>
