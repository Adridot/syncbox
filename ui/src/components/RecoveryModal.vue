<script setup lang="ts">
// A write to Rekordbox was cut short: what it was, what is known of it, and what
// can be done. Checking reads Rekordbox and never writes to it. Once nothing can
// prove the outcome, the user looks at each track and accepts it as it is.
// Opened from the banner and from the settings.
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'

import { ApiError, api } from '../api/client'
import { formatMoment, formatTime, fromUtc } from '../lib/dates'
import { describeError } from '../lib/errors'
import { useStatusStore } from '../stores/status'
import ModalShell from './ModalShell.vue'
import RecoveryTracks, { type RecoveryReview } from './RecoveryTracks.vue'

const { t } = useI18n()
const status = useStatusStore()
const busy = ref(false)
const error = ref('')
/** when the last check ended without a proof: the rest of the text is the same */
const checkedAt = ref('')
const recovery = computed(() => status.recovery)
const close = () => (status.diagnosing = false)

const when = computed(() => (recovery.value?.at ? formatMoment(fromUtc(recovery.value.at)) : ''))
const titles = computed(() => {
  const { titles: named = [], tracks = 0 } = recovery.value ?? {}
  const shown = named.map((title) => title || t('track.untitled')).join(', ')
  return shown && tracks > named.length ? t('recovery.andMore', { shown, n: tracks - named.length }) : shown
})
/** nothing the user plugs in or closes will prove it any more */
const stuck = computed(() =>
  ['database_replaced', 'links_changed', 'collection_changed', 'audio_changed', 'unreadable'].includes(
    recovery.value?.reason ?? '',
  ),
)

/** a file that is gone for good keeps the check from ending too */
const manual = computed(
  () => recovery.value?.reason === 'audio_unavailable' || (stuck.value && recovery.value?.reason !== 'unreadable'),
)
const review = ref<RecoveryReview | null>(null)
const alert = ref<HTMLElement | null>(null)
watch(alert, (shown) => shown?.scrollIntoView?.({ block: 'center' }))
const answers = ref<Record<string, boolean>>({})
const answered = computed(() => Object.keys(answers.value).length)
/** each track as it was when it was answered */
let seen = new Map<string, string>()
/** A track that still reads the same keeps its answer: any change elsewhere in
    Rekordbox asks to look again. One that cannot be linked has a single one. */
function show(found: RecoveryReview) {
  const now = new Map(found.rows.map((row) => [row.id, JSON.stringify([found.keeper, row])]))
  answers.value = Object.fromEntries(
    found.rows.flatMap(({ id, state }) => {
      if (state !== 'applied') return [[id, false]]
      return id in answers.value && now.get(id) === seen.get(id) ? [[id, answers.value[id]]] : []
    }),
  )
  seen = now
  review.value = found
}
async function look() {
  busy.value = true
  error.value = ''
  await api.get<RecoveryReview>('/api/doctor/links/review').then(
    show,
    (cause) => (error.value = describeError(cause)),
  )
  busy.value = false
}
async function accept() {
  if (!review.value || busy.value) return
  busy.value = true
  error.value = ''
  try {
    await api.post('/api/doctor/links/accept', { token: review.value.token, choices: answers.value })
    await status.refresh()
    review.value = null
  } catch (cause) {
    if (cause instanceof ApiError && cause.code === 'stale_snapshot') {
      await status.refresh()
      if (status.recoveryPending) await look()
      else review.value = null
      error.value ||= status.recoveryPending ? t('recovery.manual.stale') : ''
    } else error.value = describeError(cause)
  } finally {
    busy.value = false
  }
}

async function verify() {
  busy.value = true
  error.value = ''
  checkedAt.value = ''
  await status.verify().then(
    () => (checkedAt.value = formatTime(new Date())),
    (cause) => (error.value = describeError(cause)),
  )
  busy.value = false
}
</script>

<template>
  <ModalShell v-if="recovery" :title="t('recovery.title')" :busy="busy" @close="close">
    <div>
      <strong>{{ t(`recovery.kind.${recovery.kind}`, { name: recovery.name, n: recovery.tracks }, recovery.tracks) }}</strong>
      <p v-if="titles">{{ titles }}</p>
      <p v-if="when" class="dim">{{ t('recovery.at', { when }) }}</p>
    </div>
    <!-- above the list: that is where looking again starts -->
    <p v-if="review && error" ref="alert" class="field-error" role="alert">{{ error }}</p>
    <RecoveryTracks
      v-if="review"
      :review="review"
      :answers="answers"
      :busy="busy"
      @answer="(id, right) => (answers[id] = right)"
    />
    <div v-else role="status">
      <template v-if="status.recoveryPending">
        <p class="cue">{{ t('recovery.unknown') }}</p>
        <p v-if="recovery.reason">{{ t(`recovery.reason.${recovery.reason}`) }}</p>
        <p v-if="recovery.reason === 'database_unavailable'">
          {{ t('recovery.moved') }}
          <router-link class="link" to="/settings/folders" @click="close">{{ t('recovery.showIt') }}</router-link>
        </p>
        <p v-if="checkedAt">{{ t('recovery.still', { time: checkedAt }) }}</p>
        <p v-if="manual">
          {{ t(stuck ? 'recovery.manual.offer' : 'recovery.manual.offerFile') }}
          <button class="link" :disabled="busy" @click="look">{{ t('recovery.manual.open') }}</button>
        </p>
        <p v-if="stuck">
          {{ t('recovery.stuck') }}
          <router-link class="link" to="/settings/backups" @click="close">{{ t('recovery.backups') }}</router-link>
        </p>
      </template>
      <template v-else>
        <p>{{ t(`recovery.${recovery.state}`, { kept: recovery.kept, left: recovery.left }) }}</p>
        <p v-if="recovery.kind === 'removal' && (recovery.state === 'repaired' || recovery.kept)">{{ t('recovery.filesLeft') }}</p>
      </template>
    </div>
    <p v-if="status.recoveryPending" class="dim">{{ t(review ? 'recovery.manual.scope' : 'recovery.readsOnly') }}</p>
    <p v-if="error && !review" class="field-error" role="alert">{{ error }}</p>
    <template v-if="review" #foot>
      <span class="left" role="status">{{ t('recovery.manual.progress', { n: answered, total: review.rows.length }) }}</span>
      <button class="btn-secondary" :disabled="busy" @click="review = null">{{ t('common.back') }}</button>
      <button
        class="btn-primary"
        :disabled="busy || status.rbOpen || answered < review.rows.length"
        @click="accept"
      >
        {{ t(status.rbOpen ? 'status.closeFirst' : 'recovery.manual.accept') }}
      </button>
    </template>
    <template v-else #foot>
      <router-link class="link left" to="/settings/general" @click="close">{{ t('status.diagnostics') }}</router-link>
      <button class="btn-secondary" :disabled="busy" @click="close">{{ t('common.close') }}</button>
      <button
        v-if="status.recoveryPending"
        class="btn-primary"
        :disabled="busy || status.rbOpen"
        @click="verify"
      >
        {{ t(status.rbOpen ? 'status.closeFirst' : busy ? 'recovery.checking' : 'recovery.check') }}
      </button>
    </template>
  </ModalShell>
</template>

<style scoped>
strong {
  color: var(--text);
}
p + p {
  margin-top: 8px;
}
</style>
