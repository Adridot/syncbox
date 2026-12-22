/* A pasted Spotify link, where it is used: a new event, a followed playlist. */

import { flushPromises } from '@vue/test-utils'
import { afterEach, expect, test, vi } from 'vitest'

import { type Shown, button, press, refuse, show, stubEngine } from '../../__tests__/engine'
import FollowPlaylistModal from '../FollowPlaylistModal.vue'
import NewEventModal from '../NewEventModal.vue'

afterEach(() => vi.unstubAllGlobals())

const ID = '37i9dQZF1DXcBWIGoYBM5M'
const LINK = `https://open.spotify.com/playlist/${ID}`
const PREVIEW = `GET /api/spotify/playlists/${ID}/preview`
const enabled = (wrapper: Shown, text: string) =>
  button(wrapper, text)!.attributes('disabled') === undefined

test('a link cleared while it is checked leaves the event free to be created', async () => {
  stubEngine({ [PREVIEW]: () => new Promise(() => {}) })
  const wrapper = await show(NewEventModal)
  await wrapper.findAll('input')[1].setValue('Party')
  await wrapper.get('#event-link').setValue(LINK)
  expect(enabled(wrapper, 'Create')).toBe(false)
  await wrapper.get('#event-link').setValue('')
  expect(enabled(wrapper, 'Create')).toBe(true)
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
