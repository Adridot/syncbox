/* The engine stores UTC, as 'YYYY-MM-DD HH:MM:SS'; people read local time. */

import { i18n } from '../i18n'

export const fromUtc = (stamp: string) => new Date(`${stamp.slice(0, 19).replace(' ', 'T')}Z`)

const write = (date: Date, options: Intl.DateTimeFormatOptions) =>
  date.toLocaleString(i18n.global.locale.value, options)

export const formatTime = (date: Date) => write(date, { timeStyle: 'short' })
/** "Saturday, October 10": the year is written once, above the list */
export const formatDay = (date: Date) =>
  write(date, { weekday: 'long', day: 'numeric', month: 'long' })
export const formatDate = (date: Date) =>
  write(date, { weekday: 'long', day: 'numeric', month: 'long', year: 'numeric' })
export const formatShort = (date: Date) => write(date, { day: 'numeric', month: 'short' })
/** Days are lower case in French, even where a line starts with one. */
export const capital = (text: string) => text.charAt(0).toUpperCase() + text.slice(1)
