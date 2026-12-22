import { expect, test } from 'vitest'

import { extractPlaylistId, spotifyAppUri, spotifyUrl } from '../spotify'

const id = '37i9dQZF1DXcBWIGoYBM5M'

test('a playlist is recognised however it was copied', () => {
  for (const pasted of [
    `https://open.spotify.com/playlist/${id}?si=abc`,
    `https://open.spotify.com/intl-fr/playlist/${id}`,
    `spotify:playlist:${id}`,
    ` ${id} `,
  ])
    expect(extractPlaylistId(pasted), pasted).toBe(id)
  for (const other of [
    '',
    'not a link',
    'https://www.deezer.com/playlist/123456',
    `https://open.spotify.com/track/${id}`,
  ])
    expect(extractPlaylistId(other), other).toBeNull()
})

test('only a real id makes an address', () => {
  expect(spotifyUrl('track', id)).toBe(`https://open.spotify.com/track/${id}`)
  expect(spotifyAppUri('playlist', id)).toBe(`spotify:playlist:${id}`)
  expect(() => spotifyUrl('track', 'not-an-id')).toThrow('invalid Spotify track id')
})
