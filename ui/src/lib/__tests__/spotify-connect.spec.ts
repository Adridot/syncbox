import { defineComponent, h } from 'vue'
import { afterEach, expect, test, vi } from 'vitest'

import { press, refuse, show, stubEngine } from '../../__tests__/engine'
import { useSpotifyConnect } from '../useSpotifyConnect'

vi.mock('../../shell', async (original) => ({
  ...(await original<typeof import('../../shell')>()),
  openExternal: vi.fn(),
}))
afterEach(() => vi.unstubAllGlobals())

const Harness = defineComponent({
  setup() {
    const { connect, error } = useSpotifyConnect()
    return () => [h('button', { onClick: connect }, 'connect'), h('p', error.value ?? '')]
  },
})

test('a port already in use says which one, and what to do', async () => {
  stubEngine({ 'GET /api/spotify/authorize': () => refuse(409, 'oauth_callback_port_in_use') })
  const wrapper = await show(Harness)
  await press(wrapper, 'connect')
  expect(wrapper.get('p').text()).toContain('Another application uses port 8765')
})

test('a connection refused in the browser is told apart from no answer', async () => {
  for (const [result, sentence] of [
    ['error', 'Spotify refused the connection'],
    ['expired', 'No answer from the browser'],
    ['ok', ''],
  ]) {
    stubEngine({
      'GET /api/spotify/authorize': { url: 'https://accounts.spotify.com/authorize' },
      'GET /api/status': { spotify_authorization_result: result },
    })
    const wrapper = await show(Harness)
    await press(wrapper, 'connect')
    expect(wrapper.get('p').text(), result).toContain(sentence)
  }
})
