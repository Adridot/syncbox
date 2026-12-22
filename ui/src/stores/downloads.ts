/* The download queue lives in the engine and survives a restart; this store is
   its one mirror. Every screen reads the same states, and `finished` ticks
   whenever a job ends so the list on screen can reload. */

import { defineStore } from 'pinia'

import { api, requestConsent } from '../api/client'
import type { MissingEntry } from '../api/types'
import {
  type AcquisitionJob,
  type AcquisitionState,
  isActive,
  stateOf,
} from '../lib/acquisition'
import { describeError } from '../lib/errors'

export interface DownloadItem {
  scope: 'event' | 'library' | 'collection'
  row_id?: number | string
  content_id?: string
  deezer_track_id?: number
  relink?: boolean
  anlz_consent?: boolean
}

interface JobList {
  active?: AcquisitionJob[]
  recent?: AcquisitionJob[]
}

export const POLL_MS = 500

export const downloadKey = (scope: string, id: unknown) => `${scope}:${id}`

function jobKey(job: AcquisitionJob): string {
  const owner =
    job.scope === 'event'
      ? job.event_track_id
      : job.scope === 'library'
        ? job.library_track_id
        : null
  return downloadKey(job.scope, owner ?? job.ref)
}
/** What to ask the engine for one missing track. A collection entry is also
    pointed at the new file: that is the whole point of downloading it. */
export function downloadItem(
  entry: Pick<MissingEntry, 'scope' | 'id'>,
  deezerTrackId?: number,
): DownloadItem {
  return {
    scope: entry.scope,
    ...(entry.scope === 'collection'
      ? { content_id: String(entry.id), relink: true }
      : { row_id: entry.id }),
    ...(deezerTrackId && { deezer_track_id: deezerTrackId }),
  }
}
const itemKey = (item: DownloadItem) => downloadKey(item.scope, item.row_id ?? item.content_id)

export const useDownloadsStore = defineStore('downloads', {
  state: () => ({
    states: {} as Record<string, AcquisitionState>,
    /** the last job of each track, with what the engine says of it */
    jobs: {} as Record<string, AcquisitionJob>,
    /** jobs being followed: how many are over, out of how many */
    done: 0,
    total: 0,
    finished: 0,
  }),
  getters: {
    running: (state) => state.total > 0,
  },
  actions: {
    /** An older job never hides the one that replaced it. */
    keep(job: AcquisitionJob) {
      const known = this.jobs[jobKey(job)]
      if (known && known.id > job.id) return
      this.jobs[jobKey(job)] = { ...known, ...job }
    },
    /** Where every download stands now. Reads, and starts nothing. */
    async look() {
      try {
        const { active = [], recent = [] } = await api.get<JobList>(
          '/api/acquisition/jobs?recent=200',
        )
        for (const job of [...recent, ...active]) this.keep(job)
      } catch {
        /* what is known stays on screen */
      }
    },
    /** ONE transactional POST: the whole batch is durable in the engine
        before its worker claims anything, so quitting the app mid-way never
        truncates the queue. */
    async run(items: DownloadItem[]): Promise<{ ok: number; failed: number }> {
      // replacing the file of a collection entry: one consent for the batch
      if (items.some((item) => item.relink)) {
        if (!(await requestConsent('anlz'))) return { ok: 0, failed: 0 }
        items = items.map((item) => (item.relink ? { ...item, anlz_consent: true } : item))
      }
      const keys = items.map(itemKey)
      for (const key of keys) this.states[key] = { phase: 'queued' }
      try {
        const { jobs } = await api.post<{ jobs: AcquisitionJob[] }>(
          '/api/acquisition/jobs/batch',
          { items },
        )
        const owners = new Set(jobs.map(jobKey))
        if (jobs.length !== items.length || !keys.every((key) => owners.has(key)))
          throw new Error('Acquisition response has missing or unknown owners')
        return await this.follow(jobs)
      } catch (cause) {
        for (const key of keys)
          if (this.states[key]?.phase !== 'downloaded')
            this.states[key] = { phase: 'failed', error: describeError(cause) }
        return { ok: 0, failed: items.length }
      }
    },
    /** App start: show the last results and follow what is still running. */
    async resume() {
      try {
        const { active = [], recent = [] } = await api.get<JobList>(
          '/api/acquisition/jobs?recent=200',
        )
        for (const job of [...recent].reverse()) {
          this.states[jobKey(job)] = stateOf(job)
          this.keep(job)
        }
        await this.follow(active)
      } catch {
        /* engine unreachable: nothing to follow */
      }
    },
    async follow(jobs: AcquisitionJob[]): Promise<{ ok: number; failed: number }> {
      const waiting = new Set(jobs.map((job) => job.id))
      let ok = 0
      const read = (job: AcquisitionJob) => {
        if (!waiting.has(job.id)) return
        const state = stateOf(job)
        this.states[jobKey(job)] = state
        this.keep(job)
        if (isActive(job)) return
        waiting.delete(job.id)
        this.done += 1
        this.finished += 1
        if (state.phase === 'downloaded') ok += 1
      }
      this.total += jobs.length
      try {
        jobs.forEach(read)
        while (waiting.size) {
          await new Promise((resolve) => setTimeout(resolve, POLL_MS))
          let listed: AcquisitionJob[]
          try {
            const list = await api.get<JobList>('/api/acquisition/jobs?recent=200')
            listed = [...(list.active ?? []), ...(list.recent ?? [])]
          } catch {
            continue // the engine is restarting: its queue is still there, ask again
          }
          listed.forEach(read)
          // forgotten by the engine (it went back to a backup): nothing to wait for
          const known = new Set(listed.map((job) => job.id))
          for (const job of jobs)
            if (!known.has(job.id) && waiting.delete(job.id)) {
              delete this.states[jobKey(job)]
              delete this.jobs[jobKey(job)]
              this.done += 1
              this.finished += 1
            }
        }
        return { ok, failed: jobs.length - ok }
      } finally {
        this.done -= jobs.length - waiting.size
        this.total -= jobs.length
      }
    },
  },
})
