import { afterEach, expect, test } from 'vitest'

import { i18n } from '../../i18n'
import { capital, formatDay, formatMoment, formatNight, fromUtc } from '../dates'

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

test('the first of a month is "1er" in French, and only the first', () => {
  const at = (day: number, year = new Date().getFullYear()) => new Date(year, 6, day, 21, 30, 5)
  i18n.global.locale.value = 'fr'
  expect(formatNight(at(1))).toBe('1er juillet')
  expect(formatNight(at(11))).toBe('11 juillet')
  expect(formatNight(at(1, 2020))).toBe('1er juillet 2020')
  expect(formatDay(new Date(2026, 6, 1))).toBe('mercredi 1er juillet')
  expect(formatMoment(at(1), true)).toContain('21:30:05')
  i18n.global.locale.value = 'en'
  expect(formatNight(at(1))).toBe('July 1')
})
