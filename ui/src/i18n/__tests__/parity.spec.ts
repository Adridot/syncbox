import { expect, test, vi } from 'vitest'

import { en } from '../en'
import { fr } from '../fr'

type Node = { [key: string]: string | Node }

function flatten(node: Node, prefix = ''): Array<[key: string, text: string]> {
  return Object.entries(node).flatMap(([key, value]) =>
    typeof value === 'string' ? [[prefix + key, value]] : flatten(value, `${prefix}${key}.`),
  )
}
const texts = { en: new Map(flatten(en)), fr: new Map(flatten(fr)) }

const sources = Object.values(
  import.meta.glob<string>(['../../**/*.{vue,ts}', '!../../**/__tests__/**', '!../../i18n/**'], {
    query: '?raw',
    import: 'default',
    eager: true,
  }),
).join('\n')

test('English and French say the same things, with the same values', () => {
  expect([...texts.fr.keys()].sort()).toEqual([...texts.en.keys()].sort())
  const values = (text: string) => [...new Set(text.match(/\{\w+\}/g))].sort()
  for (const [key, text] of texts.en) {
    const french = texts.fr.get(key)!
    expect(text && french, key).toBeTruthy()
    expect(values(french), key).toEqual(values(text))
    // one | several, in both or in neither: a third form would never show
    expect(french.split(' | ').length, key).toBe(text.split(' | ').length)
    expect(text.split(' | ').length, key).toBeLessThanOrEqual(2)
  }
})

test('every text asked for exists, and every text written is asked for', () => {
  // any quoted key counts: t('a.b'), t(condition ? 'a.b' : 'a.c')
  const asked = new Set(sources.match(/(?<=')[a-zA-Z]+(\.\w+)+(?=')/g))
  // t(`errors.${code}`): the whole branch is reachable
  const branches = [...sources.matchAll(/`((?:\w+\.)+)\$\{/g)].map((match) => match[1])

  const sections = Object.keys(en)
  const unknown = [...asked].filter(
    (key) => sections.includes(key.split('.')[0]) && !texts.en.has(key),
  )
  const unused = [...texts.en.keys()].filter(
    (key) => !asked.has(key) && !branches.some((branch) => key.startsWith(branch)),
  )
  expect({ unknown, unused }).toEqual({ unknown: [], unused: [] })
})

test('until a language is picked, the interface speaks the one of the system', async () => {
  for (const [system, expected] of [
    ['fr-CA', 'fr'],
    ['de-DE', 'en'],
  ]) {
    vi.resetModules()
    vi.stubGlobal('navigator', { language: system })
    expect((await import('../index')).i18n.global.locale.value, system).toBe(expected)
  }
  vi.unstubAllGlobals()
})
