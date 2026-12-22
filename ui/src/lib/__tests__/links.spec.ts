import { expect, test } from 'vitest'

import { linksIn } from '../links'

test('a paste is cut into its links, in order, and none of them is lost', () => {
  const [a, b] = ['https://www.deezer.com/track/1', 'https://open.spotify.com/track/2']
  expect(linksIn(`${a}${b}`)).toEqual([a, b]) // a field glues the lines together
  expect(linksIn(`1. Riviera (${b}), ${a}\n${b}`)).toEqual([b, a])
  expect(linksIn('spotify:track:1spotify:track:2')).toEqual(['spotify:track:1', 'spotify:track:2'])
  expect(linksIn('www.deezer.com/track/1 http://youtu.be/x')).toEqual([a, 'https://youtu.be/x'])
  // incomplete: kept as it is, for the user to correct
  expect(linksIn(`${a} https:/deezer.com/track deezer/track/3`)).toEqual([
    a, 'https:/deezer.com/track', 'deezer/track/3',
  ])
  // the words of a set list are not links
  expect(linksIn(`[22/12/2026 AC/DC ${a}`)).toEqual([a])
  expect(linksIn(' Riviera Lumen ')).toEqual(['Riviera Lumen'])
  expect(linksIn('  ')).toEqual([])
})
