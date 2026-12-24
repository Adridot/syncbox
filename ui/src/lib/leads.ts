/* Where to get the missing tracks of a list: shops, files that look alike,
   download. The engine works it out for all of them at once. */

import { shallowRef } from 'vue'

import { api } from '../api/client'
import type { MissingEntry } from '../api/types'

export function useLeads(scope: 'event' | 'library') {
  // only ever replaced as a whole: nothing to follow inside
  const leads = shallowRef<Record<number, MissingEntry | undefined>>({})

  async function loadLeads() {
    const { entries } = await api.get<{ entries: MissingEntry[] }>(`/api/missing/${scope}`)
    leads.value = Object.fromEntries(entries.map((entry) => [entry.id, entry]))
  }
  /** The track itself until its leads are there. */
  const leadFor = (track: { id: number; title: string | null; artist: string | null }): MissingEntry => ({
    purchase_links: [],
    relink_candidates: [],
    ...track,
    ...leads.value[track.id],
    scope,
  })
  return { loadLeads, leadFor }
}
