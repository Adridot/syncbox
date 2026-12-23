/* The engine stores UTC, as 'YYYY-MM-DD HH:MM:SS'; people read local time. */

import { i18n } from '../i18n'

export const fromUtc = (stamp: string) => new Date(`${stamp.slice(0, 19).replace(' ', 'T')}Z`)

/** 'YYYY-MM-DD', a day and no hour: the same one in every time zone. */
export const fromDay = (day: string) => new Date(`${day}T12:00:00`)

function write(date: Date, options: Intl.DateTimeFormatOptions) {
  const locale = i18n.global.locale.value
  const text = date.toLocaleString(locale, options)
  // "1er juillet", that Intl does not know
  return locale === 'fr' ? text.replace(/(^| )1 (?=\p{L})/u, '$11er ') : text
}

export const formatTime = (date: Date) => write(date, { timeStyle: 'short' })
/** "Saturday, October 10, 9:30 PM", with its year when it is not this one, and
    its seconds when they tell it from another. */
export const formatMoment = (date: Date, seconds = false) =>
  i18n.global.t('settings.dayAt', {
    day: write(date, { weekday: 'long', day: 'numeric', month: 'long', ...yearOf(date) }),
    time: write(date, { timeStyle: seconds ? 'medium' : 'short' }),
  })
/** "Saturday, October 10": the year is written once, above the list */
export const formatDay = (date: Date) =>
  write(date, { weekday: 'long', day: 'numeric', month: 'long' })
export const formatDate = (date: Date) =>
  write(date, { weekday: 'long', day: 'numeric', month: 'long', year: 'numeric' })
/** "October 10", with its year when it is not this one */
export const formatNight = (date: Date) =>
  write(date, { day: 'numeric', month: 'long', ...yearOf(date) })
const yearOf = (date: Date): Intl.DateTimeFormatOptions =>
  date.getFullYear() === new Date().getFullYear() ? {} : { year: 'numeric' }
export const formatMonth = (date: Date) => write(date, { month: 'short' })
export const formatShort = (date: Date) => write(date, { day: 'numeric', month: 'short' })
/** Days are lower case in French, even where a line starts with one. */
export const capital = (text: string) => text.charAt(0).toUpperCase() + text.slice(1)
