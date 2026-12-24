/* A pasted Spotify link, where it is used: a new event, a followed playlist. */

import { flushPromises } from '@vue/test-utils'
import { afterEach, expect, test, vi } from 'vitest'

import { type Shown, button, event, press, refuse, show, stubEngine } from '../../__tests__/engine'
import FollowPlaylistModal from '../FollowPlaylistModal.vue'
import NewEventModal from '../NewEventModal.vue'

afterEach(() => vi.unstubAllGlobals())

const ID = '37i9dQZF1DXcBWIGoYBM5M'
const LINK = `https://open.spotify.com/playlist/${ID}`
const PREVIEW = `GET /api/spotify/playlists/${ID}/preview`
const enabled = (wrapper: Shown, text: string) =>
  button(wrapper, text)!.attributes('disabled') === undefined

test('a link cleared while it is checked leaves the event free to be created', async () => {
  const calls = stubEngine({ [PREVIEW]: () => new Promise(() => {}) })
  const wrapper = await show(NewEventModal)
  await wrapper.get('#event-name').setValue('Party')
  await wrapper.get('#event-link').setValue(LINK)
  expect(enabled(wrapper, 'Create')).toBe(false)
  await wrapper.get('#new-event').trigger('submit')
  expect(calls.some(({ method }) => method === 'POST')).toBe(false)
  await wrapper.get('#event-link').setValue('')
  expect(enabled(wrapper, 'Create')).toBe(true)
  await wrapper.get('#new-event').trigger('submit')
  expect(calls.at(-1)?.body).toEqual({ name: 'Party', manual: true })
  wrapper.unmount()
})

test('a malformed or refused playlist must be corrected before saving the event', async () => {
  let allowed = false
  const calls = stubEngine({
    [PREVIEW]: () => (allowed ? { name: 'House', tracks_total: 12 } : refuse(404, 'not_found')),
  })
  const wrapper = await show(NewEventModal)
  await wrapper.get('#event-name').setValue('Party')
  const link = () => wrapper.get('#event-link')
  for (const value of ['https://open.spotify.com/track/' + ID, LINK]) {
    await link().setValue(value)
    await flushPromises()
    expect(link().attributes('aria-invalid')).toBe('true')
    expect(enabled(wrapper, 'Create')).toBe(false)
    await wrapper.get('#new-event').trigger('submit')
    expect(calls.some(({ method }) => method === 'POST')).toBe(false)
  }
  allowed = true
  await link().setValue(`${LINK}?si=1`)
  await flushPromises()
  expect(enabled(wrapper, 'Create')).toBe(true)
  await wrapper.get('#new-event').trigger('submit')
  expect(calls.at(-1)?.body).toEqual({ name: 'Party', spotify_playlist_id: ID })
  wrapper.unmount()
})

test('an apply date locks the name even if the status returns to pending', async () => {
  const calls = stubEngine({})
  const wrapper = await show(NewEventModal, { event: event({ applied_at: '2026-12-01 10:00:00' }) })
  expect(wrapper.get('#event-name').attributes('readonly')).toBeDefined()
  await wrapper.get('#event-day').setValue('2026-12-28')
  await wrapper.get('#new-event').trigger('submit')
  expect(calls.at(-1)).toEqual({
    method: 'PATCH',
    path: '/api/events/1',
    body: { held_on: '2026-12-28' },
  })
  wrapper.unmount()
})

test('only a playlist on screen can be followed', async () => {
  const mine = (spotify_playlist_id: string, name: string) => ({
    spotify_playlist_id, name, owner: 'me', tracks_total: 3, image_url: null,
  })
  let answer: () => object = () => refuse(404, 'spotify_api_error', { status_code: 404 })
  const calls = stubEngine({
    'GET /api/spotify/playlists': { playlists: [mine('a', 'House'), mine('b', 'Pop')] },
    [PREVIEW]: () => answer(),
    'POST /api/sources': { id: 1 },
  })
  const wrapper = await show(FollowPlaylistModal, { followed: [], catalog: [] })
  const search = (words: string) => wrapper.get('input').setValue(words).then(flushPromises)

  await wrapper.get('[type="radio"]').setValue(true)
  await search('hou') // still there
  expect(enabled(wrapper, 'Follow')).toBe(true)
  await search('pop')
  expect(enabled(wrapper, 'Follow')).toBe(false)

  await search('')
  await wrapper.get('[type="radio"]').setValue(true)
  await search(LINK) // private: nothing to follow
  expect(enabled(wrapper, 'Follow')).toBe(false)

  answer = () => ({ name: 'Shared', owner: 'them', tracks_total: 9, image_url: null })
  await search(`${LINK}?si=1`)
  await press(wrapper, 'Follow')
  expect(calls.at(-1)!.body).toMatchObject({ spotify_playlist_id: ID, name: 'Shared' })
  wrapper.unmount()
})
