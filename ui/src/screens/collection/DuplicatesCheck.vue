<script setup lang="ts">
// Merge Rekordbox entries while leaving every audio file where it is: one
// group at a time, its copies side by side, then what the merge does.
import { computed, reactive, ref } from 'vue'
import { useI18n } from 'vue-i18n'

import { api } from '../../api/client'
import type { DuplicateGroup, DuplicateList, DuplicateMember } from '../../api/types'
import { useCheck } from '../../lib/check'
import { fileName, formatDuration, trackName } from '../../lib/tracks'
import CheckFrame from './CheckFrame.vue'
import ReviewPanel from './ReviewPanel.vue'

const emit = defineEmits<{ changed: [] }>()
const { t, locale } = useI18n()
const check = useCheck<DuplicateList>('/api/duplicates', () => emit('changed'))

// An older engine could send the other files to the trash.
const refusal = (group: DuplicateGroup) =>
  group.blocked_reason === undefined || !check.data?.fingerprint ? 'unverified' : group.blocked_reason
const choices = computed(() => {
  const groups = check.data?.groups ?? []
  return [
    { state: 'ready', groups: groups.filter((group) => !refusal(group)) },
    { state: 'blocked', groups: groups.filter(refusal) },
  ].filter((choice) => choice.groups.length)
})
/** the group on screen: the one asked for, or the first that can be merged */
const asked = ref('')
const group = computed(
  () => check.data?.groups.find(({ key }) => key === asked.value) ?? choices.value[0]?.groups[0],
)
const reviewing = ref(false)
function show(event: Event) {
  asked.value = (event.target as HTMLSelectElement).value
  reviewing.value = false
}

/** the copy to keep, in the groups where the suggested one was not the right one */
const picked = reactive<Record<string, string>>({})
const keptIn = (one: DuplicateGroup) => picked[one.key] ?? one.keeper.content_id

const blocked = computed(() => {
  if (!group.value) return null
  const keeper = group.value.members.find((copy) => copy.content_id === keptIn(group.value!))
  return refusal(group.value) ??
    (!keeper || keeper.file_missing ? 'unavailable'
      : group.value.members.some((copy) => copy !== keeper && copy.cue_count > 0) ? 'cues'
      : null)
})

const letter = (index: number) => String.fromCharCode(65 + index)
const folder = (path: string | null) => path?.split('/').slice(0, -1).join('/')
const positionsIn = (copy: DuplicateMember) =>
  (copy.playlists ?? []).map(({ name, positions }) => `${name} (${positions.join(', ')})`)
/** what tells the copies apart, one line each */
const facts = computed(() => {
  const copies = group.value?.members ?? []
  const lines: Array<[string, string[]]> = [
    ['track', copies.map(trackName)],
    ['duration', copies.map((copy) => formatDuration(copy.duration_ms))],
    ['quality', copies.map((copy) => (copy.bit_rate ? `${copy.bit_rate} kbps` : ''))],
    ['cues', copies.map((copy) => String(copy.cue_count || ''))],
    ['tags', copies.map((copy) => copy.tags.join(', '))],
    ['playlists', copies.map((copy) => positionsIn(copy).join('\n'))],
    ['plays', copies.map((copy) => String(copy.play_count || ''))],
  ]
  // the heading already names the track, when they all have the same name
  return lines.filter(([name, values]) => name !== 'track' || new Set(values).size > 1)
})

/** what the merge does: the group is the one that was open when asked */
const planned = ref('')
function open() {
  planned.value = group.value!.key
  reviewing.value = true
}
const freeze = () => {
  const one = check.data?.groups.find(({ key }) => key === planned.value)
  const members = one?.members ?? []
  const index = members.findIndex((copy) => copy.content_id === keptIn(one!))
  const keeper = members[index]
  const others = members.filter((copy) => copy !== keeper)
  const places = new Map<string, { name: string; moved: number[]; kept: number[] }>()
  for (const copy of members)
    for (const { id, name, positions } of copy.playlists ?? []) {
      const place = places.get(id) ?? { name, moved: [], kept: [] }
      place[copy === keeper ? 'kept' : 'moved'].push(...positions)
      places.set(id, place)
    }
  return {
    lines: members.map((copy) => ({
      id: copy.content_id,
      name: fileName(copy.file_path),
      effect: JSON.stringify([copy === keeper, copy.cue_count, copy.tags, copy.playlists, copy.file_path]),
    })),
    keeper,
    others,
    letters: { kept: letter(index), replaced: others.map((copy) => letter(members.indexOf(copy))) },
    added: [...new Set(others.flatMap((copy) => copy.tags))].filter((tag) => !keeper.tags.includes(tag)),
    places: [...places.values()]
      .filter(({ moved }) => moved.length)
      .map(({ name, moved, kept }) => ({ name, moved: moved.sort((a, b) => a - b), kept })),
    plays: others.reduce((sum, copy) => sum + (copy.play_count ?? 0), 0),
    review: {
      keeper_content_id: keeper?.content_id,
      loser_content_ids: others.map((copy) => copy.content_id),
      fingerprint: check.data?.fingerprint,
    },
  }
}
type Plan = ReturnType<typeof freeze>
const listed = (items: Array<string | number>) =>
  new Intl.ListFormat(locale.value).format(items.map(String))

const dismiss = (one: DuplicateGroup) =>
  check.run(async () => {
    await api.post('/api/duplicates/dismiss', { group_key: one.key })
    return t('collection.duplicates.dismissed')
  })
</script>

<template>
  <CheckFrame name="duplicates" :check="check" :count="check.data?.groups.length ?? null">
    <div v-if="group" class="table-body">
      <label v-if="check.data!.groups.length > 1" class="hint groups">
        {{ t('collection.duplicates.group') }}
        <select :value="group.key" :disabled="check.busy" @change="show">
          <optgroup
            v-for="choice in choices"
            :key="choice.state"
            :label="t(`collection.duplicates.${choice.state}`, choice.groups.length)"
          >
            <option v-for="one in choice.groups" :key="one.key" :value="one.key">
              {{ trackName(one.members[0]) || t('track.untitled') }}
            </option>
          </optgroup>
        </select>
      </label>
      <header class="detail-head">
        <div>
          <h2>{{ trackName(group.members[0]) || t('track.untitled') }}</h2>
          <p v-if="blocked" class="cue" role="status">{{ t(`errors.duplicate_${blocked}`) }}</p>
          <p v-else class="soft">{{ t(`collection.duplicates.reason.${group.keeper.reason}`) }}</p>
        </div>
        <button class="btn-secondary" :disabled="check.busy || reviewing" @click="dismiss(group)">
          {{ t('collection.duplicates.dismiss') }}
        </button>
        <button
          :class="reviewing ? 'btn-secondary' : 'btn-primary'"
          :disabled="check.busy || reviewing || !!blocked"
          @click="open"
        >
          {{ t('collection.duplicates.review') }}
        </button>
      </header>
      <!-- tabindex: with more copies than the window holds, the keyboard scrolls -->
      <div class="copies" tabindex="0" role="group" :aria-label="t('collection.duplicates.compare')">
        <table>
          <thead>
            <tr>
              <td />
              <th v-for="(copy, index) in group.members" :key="copy.content_id" scope="col">
                <label class="check">
                  <input
                    type="radio"
                    :name="group.key"
                    :checked="copy.content_id === keptIn(group)"
                    :disabled="check.busy || !!refusal(group)"
                    @change="picked[group.key] = copy.content_id"
                  />
                  {{ t('collection.duplicates.copy', { letter: letter(index) }) }}
                  <span v-if="!refusal(group)" :class="copy.content_id === keptIn(group) ? 'play' : 'dim'">
                    {{ t(`collection.duplicates.${copy.content_id === keptIn(group) ? 'kept' : 'replaced'}`) }}
                  </span>
                </label>
              </th>
            </tr>
          </thead>
          <tbody>
            <tr>
              <th scope="row">{{ t('collection.duplicates.fact.file') }}</th>
              <td v-for="copy in group.members" :key="copy.content_id">
                {{ fileName(copy.file_path) }}
                <span class="path">{{ folder(copy.file_path) }}</span>
                <span v-if="copy.file_missing" class="stop">
                  {{ copy.drive ? t('collection.onDrive', { drive: copy.drive }) : t('collection.duplicates.noFile') }}
                </span>
              </td>
            </tr>
            <tr v-for="[name, values] in facts" :key="name">
              <th scope="row">{{ t(`collection.duplicates.fact.${name}`) }}</th>
              <td v-for="(value, index) in values" :key="index" :class="{ dim: !value }">{{ value || '–' }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>

    <template v-if="reviewing" #panel>
      <ReviewPanel
        v-slot="{ plan }"
        :check="check"
        :title="t('collection.duplicates.reviewTitle')"
        :freeze="freeze"
        :send="(review) => api.post('/api/duplicates/resolve', review)"
        :confirm="(plan: Plan) => t('collection.duplicates.keep', plan.others.length)"
        :done="(plan: Plan) => t('collection.duplicates.merged', plan.others.length)"
        :note="t('collection.duplicates.filesStay')"
        @close="reviewing = false"
      >
        <h2>{{ trackName(plan.keeper) || t('track.untitled') }}</h2>
        <p>
          {{ t('collection.duplicates.moves', { from: listed(plan.letters.replaced), to: plan.letters.kept }, plan.others.length) }}
        </p>
        <dl class="facts">
          <dt>{{ t('collection.duplicates.fact.cues') }}</dt>
          <dd>
            {{ plan.keeper.cue_count
              ? t('collection.duplicates.cuesKept', { n: plan.keeper.cue_count, copy: plan.letters.kept })
              : t('collection.duplicates.nothing') }}
          </dd>
          <dt>{{ t('collection.duplicates.fact.tags') }}</dt>
          <dd>
            <span v-if="!plan.keeper.tags.length && !plan.added.length">{{ t('collection.duplicates.nothing') }}</span>
            {{ plan.keeper.tags.join(', ') }}
            <span v-for="tag in plan.added" :key="tag" class="line play">+ {{ tag }}</span>
          </dd>
          <template v-for="(place, index) in plan.places" :key="index">
            <dt>{{ place.name }}</dt>
            <dd>
              {{ t('collection.duplicates.positions', { list: listed(place.moved) }, place.moved.length) }}
              <span v-if="place.kept.length" class="line dim">
                {{ t('collection.duplicates.already', { copy: plan.letters.kept, list: listed(place.kept) }) }}
              </span>
            </dd>
          </template>
          <template v-if="!plan.places.length">
            <dt>{{ t('collection.duplicates.fact.playlists') }}</dt>
            <dd>{{ t('collection.duplicates.noMove') }}</dd>
          </template>
        </dl>
        <p v-if="plan.plays" class="cue">{{ t('collection.duplicates.playsLost', plan.plays) }}</p>
        <div>
          <p>{{ t('collection.duplicates.filesHere') }}</p>
          <p v-for="copy in [plan.keeper, ...plan.others]" :key="copy.content_id" class="path">
            {{ copy.file_path }}
          </p>
        </div>
      </ReviewPanel>
    </template>
  </CheckFrame>
</template>

<style scoped>
.groups {
  padding-top: 12px;
  padding-bottom: 0;
}
.groups select {
  flex: 0 1 420px;
}
.copies {
  overflow-x: auto;
  padding: 0 20px 20px;
}
table {
  width: 100%;
  border-collapse: collapse;
}
th,
td {
  min-width: 170px;
  height: var(--row);
  padding: 8px 14px 8px 0;
  border-bottom: 1px solid var(--line-soft);
  font-weight: 400;
  text-align: left;
  vertical-align: top;
  overflow-wrap: anywhere;
  white-space: pre-line;
}
thead th {
  font-weight: 600;
}
tr > :first-child {
  position: sticky;
  left: 0;
  width: 96px;
  min-width: 96px;
  background: var(--bg-base);
  color: var(--text-dim);
}
td > span,
.line {
  display: block;
}
</style>
