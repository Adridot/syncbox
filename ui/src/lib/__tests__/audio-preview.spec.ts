import { afterEach, expect, test, vi } from 'vitest'

import { api } from '../../api/client'
import { type PreviewTrack, previewFor, useAudioPreview } from '../audioPreview'

const player = useAudioPreview()
const row: PreviewTrack = { title: 'Example', artist: 'Test' }
const calls: Clip[] = []
class Clip {
  src = ''
  currentTime = 0
  duration = 180
  ontimeupdate?: () => void
  onended?: () => void
  onerror?: () => void
  pause = vi.fn()
  play = vi.fn().mockResolvedValue(undefined)
  load = vi.fn()
  removeAttribute = vi.fn()
  constructor() { calls.push(this) }
}

afterEach(() => {
  player.stop()
  calls.length = 0
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

test.each(['spotify', 'youtube', 'soundcloud', 'deezer'])('%s prefers a verified local track', (provider) => {
  const item = { ...row, source_provider: provider, source_item_id: '123', id: 8, event_id: 2 }
  expect(previewFor({ ...item, content_id: '7', status: 'matched' })?.key).toBe('collection/7')
  expect(previewFor({ ...item, staging_file_path: '/music/demo.wav', status: 'ready' })?.key).toBe('event/8')
  expect(previewFor(item)?.key ?? null).toBe(provider === 'deezer' ? 'deezer/123' : null)
})

test('streamed history, unavailable tracks and match suggestions cannot select a local file', () => {
  const linked = { ...row, content_id: '9' }
  expect(previewFor({ ...linked, uuid: 'play', spotify_track_id: '123' })).toBeNull()
  expect(previewFor({ ...linked, status: 'ambiguous' })).toBeNull()
  expect(previewFor({ ...linked, status: 'matched', review_identity: null })).toBeNull()
  expect(previewFor({ ...linked, unreachable: { reason: 'drive_unplugged' } })).toBeNull()
  expect(previewFor({ ...linked, uuid: 'local' })?.key).toBe('collection/9')
  expect(previewFor({ ...row, status: 'ready', id: 4, source_id: 1, staging_file_path: '/a.wav' })?.key)
    .toBe('library/4')
})

test('one click stops the previous recording, stale events are ignored, and playback is capped', async () => {
  vi.stubGlobal('Audio', Clip)
  const one = previewFor({ ...row, content_id: 'one' })!
  const two = previewFor({ ...row, content_id: 'two' })!
  await player.toggle(one, 'One')
  await player.toggle(two, 'Two')
  expect(calls[0].pause).toHaveBeenCalledOnce()
  calls[0].onerror!()
  calls[0].onended!()
  expect(player.current.value?.title).toBe('Two')
  expect(player.failed.value).toBe(false)
  calls[1].currentTime = 30
  calls[1].ontimeupdate!()
  expect(calls[1].pause).toHaveBeenCalledOnce()
  expect(player.current.value).toBeNull()
  await player.toggle(one, 'One')
  await player.toggle(one, 'One')
  expect(calls).toHaveLength(3)
  expect(player.current.value).toBeNull()
})

test('a late Deezer lookup cannot interrupt local playback or restart after cancellation', async () => {
  vi.stubGlobal('Audio', Clip)
  let finish!: (value: { url: string }) => void
  const get = vi.spyOn(api, 'get').mockImplementation(() => new Promise(resolve => { finish = resolve }))
  const lookup = player.toggle(previewFor({ ...row, source_provider: 'deezer', source_item_id: '123' })!, 'Remote')
  expect(get).toHaveBeenCalledWith('/api/previews/deezer/123')
  await player.toggle(previewFor({ ...row, content_id: '2' })!, 'Local')
  finish({ url: 'https://cdnt-preview.dzcdn.net/example' })
  await lookup
  expect(calls).toHaveLength(1)
  expect(calls[0].src).toMatch(/local\/collection\/2$/)
  expect(player.current.value?.title).toBe('Local')
})

test('Deezer previews are limited to provider media hosts and failures can be retried', async () => {
  vi.stubGlobal('Audio', Clip)
  const bad = previewFor({ ...row, id: 2, preview_url: 'https://foreign.example/audio' })!
  await player.toggle(bad, 'Example')
  expect(player.failed.value).toBe(true)
  expect(calls).toHaveLength(0)
  const good = previewFor({ ...row, id: 2, preview_url: 'https://cdnt-preview.dzcdn.net/example' })!
  await player.toggle(good, 'Example')
  expect(calls[0].src).toBe(good.src)
  calls[0].onended!()
  expect(player.current.value).toBeNull()
})
