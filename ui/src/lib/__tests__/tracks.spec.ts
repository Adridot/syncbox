import { expect, test } from 'vitest'

import { formatDuration, formatSize, looksSame, stateLabel, toneOf } from '../tracks'

test('a download shows over the state of its track, and a poor file says so', () => {
  expect(toneOf('missing')).toBe('todo')
  expect(toneOf('missing', { phase: 'running' })).toBe('busy')
  expect(toneOf('ready', { phase: 'downloaded' })).toBe('ready')
  expect(toneOf('applied')).toBe('done')

  expect(stateLabel('missing', { phase: 'queued' })).toBe('Waiting')
  expect(stateLabel('ready', { phase: 'downloaded', quality: 1 })).toBe('Downloaded')
  expect(stateLabel('ready', { phase: 'downloaded', quality: 0 })).toBe('Downloaded, 128 kbps only')
  expect(stateLabel('from_a_later_version')).toBe('To find')
})

test('two titles look the same when only spaces or accents are written otherwise', () => {
  expect(looksSame('Voyage  Voyage ', 'Voyage\u00a0Voyage')).toBe(true)
  expect(looksSame('E\u0301te\u0301', '\u00c9t\u00e9')).toBe(true) // letter + mark, or one character
  expect(looksSame('Ete', '\u00c9t\u00e9')).toBe(false)
  expect(looksSame('Song (feat. X)', 'Song')).toBe(false)
})

test('durations and sizes read like on a player and in the Finder', () => {
  expect(formatDuration(272_000)).toBe('4:32')
  expect(formatDuration(null)).toBe('')
  expect(formatSize(61_234_567)).toBe('61 MB')
  expect(formatSize(2_870_000_000)).toBe('2.9 GB')
})
