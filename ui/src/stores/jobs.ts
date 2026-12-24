/* Jobs in progress, from the engine's single SSE stream. Progress is
   decoration only: the HTTP response of the action stays the authority. */

import { defineStore } from 'pinia'

import { connectJobStream, type JobProgressEvent } from '../api/sse'

export const useJobsStore = defineStore('jobs', {
  state: () => ({
    /** keyed by kind: the engine runs one job of a kind at a time */
    active: {} as Record<string, JobProgressEvent>,
  }),
  actions: {
    /** Call once at app boot. */
    start() {
      connectJobStream({
        onProgress: (event) => {
          this.active[event.kind] = event
        },
        onDone: (event) => {
          delete this.active[event.kind]
        },
        // nothing is replayed after a reconnection: what was active is stale
        onOpen: () => {
          this.active = {}
        },
        onError: () => {
          this.active = {}
        },
      })
    },
  },
})
