import { expect, test } from 'vitest'

import { acquisitionDetails, acquisitionError } from '../acquisition'

test('a converted file tells the quality of its source, and what is not known', () => {
  const details = acquisitionDetails({
    phase: 'downloaded',
    processing: 'transcode',
    sourceProperties: JSON.stringify({ codec: 'opus', bitrate_kbps: null }),
    outputProperties: JSON.stringify({ codec: 'mp3', sample_rate: 48000, bitrate: 320000 }),
  })
  expect(details).toContain('Source: opus, ?')
  expect(details).toContain('File: mp3, 48000 Hz')
  expect(details).toContain('The quality is that of the source.')
  expect(details).not.toContain('320') // converting does not improve anything
})

test('a failed download says what to do, never a technical name', () => {
  for (const [reason, sentence] of [
    ['streamrip_NonStreamableError: x', 'Deezer does not offer this version'],
    ['streamrip_AuthenticationError', 'Your Deezer session has expired'],
    ['downloaded_file_is_not_full_track', 'Deezer only gave an extract'],
    ['isrc_not_resolved', 'Not found on Deezer'],
    ['web_audio_component_missing', 'Install the YouTube and SoundCloud add-on'],
  ])
    expect(acquisitionError(reason), reason).toContain(sentence)
  // unknown: shown as it is rather than hidden
  expect(acquisitionError('disk full')).toBe('disk full')
  expect(acquisitionError(undefined)).toBe('')
})
