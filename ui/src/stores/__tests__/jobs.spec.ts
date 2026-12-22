import { createPinia, setActivePinia } from 'pinia'
import { expect, test, vi } from 'vitest'

import { connectJobStream } from '../../api/sse'
import { useJobsStore } from '../jobs'

vi.mock('../../api/sse', () => ({ connectJobStream: vi.fn() }))

function startedJobs() {
  setActivePinia(createPinia())
  const jobs = useJobsStore()
  jobs.start()
  return { jobs, stream: vi.mocked(connectJobStream).mock.lastCall![0] }
}
const progress = { job: 'first', kind: 'events.reapply', done: 0, total: 1, pct: 0 }

test('a job that failed is over, and a later one of its kind shows again', () => {
  const { jobs, stream } = startedJobs()
  stream.onProgress?.(progress)
  expect(Object.keys(jobs.active)).toEqual(['events.reapply'])
  stream.onDone?.({ job: 'first', kind: progress.kind, status: 'failed' })
  expect(jobs.active).toEqual({})
  stream.onProgress?.({ ...progress, job: 'retry' })
  expect(jobs.active['events.reapply'].job).toBe('retry')
})

test('nothing stays "in progress" when the stream is cut or comes back', () => {
  const { jobs, stream } = startedJobs()
  for (const cut of [stream.onError, stream.onOpen]) {
    stream.onProgress?.(progress)
    cut?.()
    expect(jobs.active).toEqual({})
  }
})
