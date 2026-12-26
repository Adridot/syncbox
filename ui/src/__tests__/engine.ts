/* What the interface tests share: a stand-in for the engine, the app around a
   component, and rows shaped like the engine's. */

import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { vi } from 'vitest'
import type { Component } from 'vue'

import type { EventSummary, EventTrack, LibraryTrack } from '../api/types'
import { i18n } from '../i18n'
import { router } from '../router'

interface Call {
  method: string
  path: string
  body: any
}

/** A refusal, in the engine's own envelope. */
export const refuse = (status: number, error: string, more: object = {}) =>
  Response.json({ error, message: error, ...more }, { status })

/** Answers by "METHOD /path", and returns what was asked so far. A function
    gets the body, and the query of the address. */
export function stubEngine(
  routes: Record<string, object | ((body: Call['body'], query: URLSearchParams) => unknown)>,
): Call[] {
  const calls: Call[] = []
  vi.stubGlobal('fetch', async (url: string, init: RequestInit = {}) => {
    const { method = 'GET', body } = init
    const { pathname: path, searchParams } = new URL(url)
    calls.push({ method, path, body: body && JSON.parse(String(body)) })
    const route = routes[`${method} ${path}`]
    const answer = typeof route === 'function' ? await route(calls.at(-1)!.body, searchParams) : route
    return answer instanceof Response ? answer : Response.json(answer ?? {})
  })
  return calls
}

/** Mounts with fresh stores, that `prepare` can fill first. Dialogs are
    rendered in place, and built anew at each change (the teleport stub does
    that): look their parts up again. */
export async function show(component: Component, props: object = {}, prepare = () => {}) {
  const pinia = createPinia()
  setActivePinia(pinia)
  prepare()
  const wrapper = mount(component, {
    props,
    global: { plugins: [pinia, i18n, router], stubs: { teleport: true } },
  })
  await flushPromises()
  return wrapper
}
export type Shown = Awaited<ReturnType<typeof show>>

/** The button that says this, or starts with it. */
export const button = (wrapper: Shown, text: string) =>
  wrapper.findAll('button').find((one) => one.text().startsWith(text))

export async function press(wrapper: Shown, text: string) {
  const found = button(wrapper, text)
  if (!found) throw new Error(`no button "${text}" in: ${wrapper.text()}`)
  await found.trigger('click')
  await flushPromises()
}

export const event = (over: Partial<EventSummary> = {}): EventSummary => ({
  id: 1,
  name: 'Summer Set',
  slug: 'summer-set',
  default_tag: 'Summer Set',
  spotify_playlist_id: '37i9dQZF1DXcBWIGoYBM5M',
  staging_dir: '/Music/_syncbox/events/summer-set',
  status: 'pending',
  applied_at: null,
  created_at: '2026-08-01 10:00:00',
  held_on: null,
  pinned: 0,
  counts: {},
  ...over,
})

export const eventTrack = (over: Partial<EventTrack> = {}): EventTrack => ({
  id: 1,
  event_id: 1,
  spotify_track_id: '4cOdK2wGLETKBW3PvgPWqT',
  title: 'Title',
  artist: 'Artist',
  duration_ms: null,
  isrc: null,
  status: 'ready',
  content_id: null,
  confidence: 100,
  staging_file_path: null,
  review_identity: 'event-recording',
  added_after_apply: 0,
  prior_status: null,
  origin: 'playlist',
  adopted: false,
  duplicates_collection: false,
  duplicate_title: null,
  duplicate_artist: null,
  ...over,
})

export const libraryTrack = (over: Partial<LibraryTrack> = {}): LibraryTrack => ({
  id: 1,
  source_id: 1,
  spotify_track_id: '4cOdK2wGLETKBW3PvgPWqT',
  title: 'Title',
  artist: 'Artist',
  duration_ms: null,
  isrc: null,
  status: 'matched',
  content_id: 'c1',
  match_method: 'isrc',
  confidence: 100,
  staging_file_path: null,
  review_identity: 'library-recording',
  tags: [],
  prior_status: null,
  tag_status: ['matched', 'imported'].includes(over.status ?? 'matched') ? 'checked' : 'not_applicable',
  missing_tags: [],
  current_tags: [],
  ...over,
})
