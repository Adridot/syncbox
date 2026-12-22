import { afterEach, expect, test } from 'vitest'

import { i18n } from '../../i18n'
import { capital, formatDay, fromUtc } from '../dates'

afterEach(() => {
  i18n.global.locale.value = 'en'
})

test('what the engine stores is UTC, and is read as such', () => {
  for (const stamp of ['2026-10-10 19:00:00', '2026-10-10T19:00:00', '2026-10-10 19:00:00.123456'])
    expect(fromUtc(stamp).toISOString(), stamp).toBe('2026-10-10T19:00:00.000Z')
})

test('a day follows the language of the app, with a capital when it starts a line', () => {
  const day = new Date(2026, 9, 17)
  expect(formatDay(day)).toBe('Saturday, October 17')
  i18n.global.locale.value = 'fr'
  expect(formatDay(day)).toBe('samedi 17 octobre')
  expect(capital(formatDay(day))).toBe('Samedi 17 octobre')
})
