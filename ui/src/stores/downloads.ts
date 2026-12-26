/* The download queue lives in the engine and survives a restart; this store is
   its one mirror. Every screen reads the same states, and `finished` ticks
   whenever a job ends so the list on screen can reload. */

import { defineStore } from 'pinia'

import { ApiError, api, requestConsent } from '../api/client'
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
/** how many finished jobs the engine tells at most */
const RECENT = 200
async function listJobs() {
  const { active = [], recent = [] } = await api.get<JobList>(
    `/api/acquisition/jobs?recent=${RECENT}`,
  )
  return { active, recent }
}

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
    /** the last job of each track, as the engine tells it. A state without a
        job is a request that is leaving, or that did not reach the engine. */
    jobs: {} as Record<string, AcquisitionJob>,
    /** jobs being followed: how many are over, out of how many */
    done: 0,
    total: 0,
    finished: 0,
    /** their numbers: one job is followed once, whoever asks */
    followed: new Set<number>(),
  }),
  getters: {
    running: (state) => state.total > 0,
  },
  actions: {
    /** A backup can reuse job and track IDs. Replacing the jobs object also
        lets requests still in flight recognize the end of their queue. */
    afterRestore() {
      this.$reset()
      return this.resume()
    },
    /** The one place where an answer of the engine is written down. */
    record(job: AcquisitionJob) {
      const key = jobKey(job)
      const known = this.jobs[key]
      // each poll repeats the whole queue: what did not move is not drawn again
      if (JSON.stringify(known) === JSON.stringify(job)) return
      // a slower answer, from before the end of the job. Later than its end, it
      // is a new attempt: the engine can start the same job again.
      const later = (job.updated_at ?? '') > (known?.updated_at ?? '')
      if (known?.id === job.id && isActive(job) && !isActive(known) && !later) return
      this.jobs[key] = job
      this.states[key] = stateOf(job)
    },
    /** Its track is gone, and the engine may give its number to a new one. */
    forget(key: string) {
      delete this.jobs[key]
      delete this.states[key]
    },
    /** Where every download stands now. Reads, and starts nothing. What the
        engine does not tell any more (deleted event, imported data) goes. */
    async look() {
      const queue = this.jobs
      const before = new Set(Object.values(queue).map((job) => job.id))
      const list = await listJobs().catch(() => null)
      if (!list || queue !== this.jobs) return
      const listed = [...list.active, ...list.recent].sort((a, b) => a.id - b.id)
      // an older job never hides the one that replaced it
      const last = new Map(listed.map((job) => [jobKey(job), job]))
      const ids = new Set(listed.map((job) => job.id))
      // below that, a job can be too old to be told rather than gone
      const oldest = list.recent.length < RECENT ? 0 : Math.min(...list.recent.map((job) => job.id))
      for (const [key, job] of Object.entries(this.jobs)) {
        if (ids.has(job.id)) continue
        if (!before.has(job.id)) {
          last.delete(key) // sent while the engine was answering
          continue
        }
        delete this.jobs[key]
        if (job.id >= oldest || isActive(job)) delete this.states[key]
      }
      last.forEach(this.record)
    },
    /** ONE transactional POST: the whole batch is durable in the engine
        before its worker claims anything, so quitting the app mid-way never
        truncates the queue. `refused`: why the engine took none of them. */
    async run(items: DownloadItem[]): Promise<{ ok: number; failed: number; refused?: string }> {
      const queue = this.jobs
      // replacing the file of a collection entry: one consent for the batch
      if (items.some((item) => item.relink)) {
        if (!(await requestConsent('anlz')) || queue !== this.jobs) return { ok: 0, failed: 0 }
        items = items.map((item) => (item.relink ? { ...item, anlz_consent: true } : item))
      }
      const keys = items.map(itemKey)
      const before = { ...this.states }
      for (const key of keys) this.states[key] = { phase: 'queued' }
      try {
        const { jobs } = await api.post<{ jobs: AcquisitionJob[] }>(
          '/api/acquisition/jobs/batch',
          { items },
        )
        if (queue !== this.jobs) return { ok: 0, failed: 0 }
        const owners = new Set(jobs.map(jobKey))
        if (jobs.length !== items.length || !keys.every((key) => owners.has(key)))
          throw new Error('Acquisition response has missing or unknown owners')
        return await this.follow(jobs)
      } catch (cause) {
        if (queue !== this.jobs) return { ok: 0, failed: 0 }
        // one of them is enough to refuse a batch: it says nothing of each track
        if (cause instanceof ApiError && items.length > 1) {
          for (const key of keys)
            if (before[key]) this.states[key] = before[key]
            else delete this.states[key]
          return { ok: 0, failed: items.length, refused: describeError(cause) }
        }
        for (const key of keys)
          if (this.states[key]?.phase !== 'downloaded')
            this.states[key] = { phase: 'failed', error: describeError(cause) }
        return { ok: 0, failed: items.length }
      }
    },
    /** On opening and on return: show the last results, and follow what is
        still running and that nothing follows yet. */
    async resume() {
      await this.look()
      await this.follow(
        Object.values(this.jobs).filter((job) => isActive(job) && !this.followed.has(job.id)),
      )
    },
    async follow(jobs: AcquisitionJob[]): Promise<{ ok: number; failed: number }> {
      const queue = this.jobs
      const waiting = new Set(jobs.map((job) => job.id))
      // the queue can be read again before the answer to the request that
      // filled it: whoever sees a job first counts it
      const own = new Set([...waiting].filter((id) => !this.followed.has(id)))
      const over = (id: number) => {
        waiting.delete(id)
        if (!own.has(id)) return
        this.followed.delete(id)
        this.done += 1
        this.finished += 1
      }
      let ok = 0
      const read = (job: AcquisitionJob) => {
        if (!waiting.has(job.id)) return
        this.record(job)
        if (isActive(job)) return
        over(job.id)
        if (stateOf(job).phase === 'downloaded') ok += 1
      }
      this.total += own.size
      for (const id of own) this.followed.add(id)
      try {
        jobs.forEach(read)
        while (waiting.size) {
          await new Promise((resolve) => setTimeout(resolve, POLL_MS))
          if (queue !== this.jobs) break
          let listed: AcquisitionJob[]
          try {
            const { active, recent } = await listJobs()
            if (queue !== this.jobs) break
            listed = [...active, ...recent]
          } catch {
            continue // the engine is restarting: its queue is still there, ask again
          }
          listed.forEach(read)
          // forgotten by the engine (it went back to a backup): nothing to wait for
          const known = new Set(listed.map((job) => job.id))
          for (const job of jobs)
            if (!known.has(job.id) && waiting.has(job.id)) {
              // unless another track, or another job, took its place since
              if (this.jobs[jobKey(job)]?.id === job.id) this.forget(jobKey(job))
              over(job.id)
            }
        }
        return { ok, failed: jobs.length - ok }
      } finally {
        if (queue === this.jobs) {
          this.done -= own.size
          this.total -= own.size
        }
      }
    },
  },
})
