/* The engine stores UTC, as 'YYYY-MM-DD HH:MM:SS'; people read local time. */

import { i18n } from '../i18n'

export const fromUtc = (stamp: string) => new Date(`${stamp.slice(0, 19).replace(' ', 'T')}Z`)

/** 'YYYY-MM-DD', a day and no hour: the same one in every time zone. */
export const fromDay = (day: string) => new Date(`${day}T12:00:00`)

const write = (date: Date, options: Intl.DateTimeFormatOptions) =>
  date.toLocaleString(i18n.global.locale.value, options)

export const formatTime = (date: Date) => write(date, { timeStyle: 'short' })
/** "Saturday, October 10": the year is written once, above the list */
export const formatDay = (date: Date) =>
  write(date, { weekday: 'long', day: 'numeric', month: 'long' })
export const formatDate = (date: Date) =>
  write(date, { weekday: 'long', day: 'numeric', month: 'long', year: 'numeric' })
/** "October 10", with its year when it is not this one */
export const formatNight = (date: Date) =>
  write(date, {
    day: 'numeric',
    month: 'long',
    ...(date.getFullYear() !== new Date().getFullYear() && { year: 'numeric' }),
  })
export const formatMonth = (date: Date) => write(date, { month: 'short' })
export const formatShort = (date: Date) => write(date, { day: 'numeric', month: 'short' })
/** Days are lower case in French, even where a line starts with one. */
export const capital = (text: string) => text.charAt(0).toUpperCase() + text.slice(1)
