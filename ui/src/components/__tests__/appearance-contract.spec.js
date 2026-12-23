/* What only shows in the packaged app, in WebKit: checked on the sources. */

import { readdirSync, readFileSync } from 'node:fs'
import { join, resolve } from 'node:path'

import { expect, test } from 'vitest'

const read = (path) => readFileSync(resolve(process.cwd(), path), 'utf8')

const indexHtml = read('index.html')
const baseCss = read('src/styles/base.css')
const tokensCss = read('src/styles/tokens.css')
const attribution = read('src/components/SpotifyAttributionLink.vue')
const styles = readdirSync(resolve(process.cwd(), 'src'), { recursive: true })
  .filter((path) => /\.(css|vue)$/.test(path))
  .map((path) => read(join('src', path)))
  .join('\n')

test('the window is dark before the first line of script runs', () => {
  const scheme = indexHtml.indexOf('<meta name="color-scheme" content="dark" />')
  const script = indexHtml.indexOf('<script type="module" src="/src/main.ts"></script>')
  expect(scheme).toBeGreaterThan(-1)
  expect(scheme).toBeLessThan(script)
})

test('scrollbars keep the native behaviour, only their colour is ours', () => {
  expect(baseCss).toMatch(/:root\s*\{[^}]*color-scheme:\s*dark\s*;/s)
  expect(baseCss).toMatch(
    /@supports\s*\(scrollbar-color:\s*auto\)\s*\{\s*:root\s*\{[^}]*scrollbar-color:\s*var\(--line-strong\)\s+transparent\s*;/s,
  )
  expect(styles).not.toMatch(/\bscrollbar-width\s*:/)
  expect(styles).not.toMatch(/::-webkit-scrollbar/)
})

test('the title bar leaves room for the buttons of the window', () => {
  expect(tokensCss).toMatch(/--top-chrome-height:\s*52px\s*;/)
  expect(tokensCss).toMatch(/--traffic-light-clearance:\s*90px\s*;/)
  const bar = read('src/components/TitleBar.vue').match(/\.titlebar\s*\{([^}]*)\}/s)[1]
  expect(bar).toContain('height: var(--top-chrome-height);')
  expect(bar).toContain('var(--traffic-light-clearance)')
  // the first-run page covers the bar: same height, so it drags the same way
  expect(read('src/components/SetupOverlay.vue')).toContain('height: var(--top-chrome-height);')
})

test('dragging over a control never selects its label; content stays selectable', () => {
  const controls = baseCss.match(/\.titlebar,\s*button,[^{]*\{([^}]*)\}/s)[1]
  expect(controls).toMatch(/-webkit-user-select:\s*none\s*;/)
  expect(controls).toMatch(/[^-]user-select:\s*none\s*;/)
  expect(baseCss).not.toMatch(/(?:html|body|#app)\s*\{[^}]*user-select:\s*none\s*;/s)

  // what one copies: paths, messages, and what is typed in a field
  expect(baseCss).toMatch(/\.path\s*\{[^}]*-webkit-user-select:\s*text\s*;/s)
  expect(baseCss).toMatch(/input[^{]*\{[^}]*-webkit-user-select:\s*text\s*;/s)
  expect(read('src/components/NoticeBar.vue')).toMatch(/-webkit-user-select:\s*text\s*;/)
})

test('the arrow to Spotify never relies on :hover or opacity to hide', () => {
  // WKWebView keeps a stale :hover while rows scroll under the pointer, and
  // leaves the pixels of a fading icon behind when its row moves away: the icon
  // is taken out of the page instead (v-if), on explicit pointer events.
  expect(styles).not.toMatch(/\.hover-reveal:hover/)
  expect(attribution).not.toMatch(/opacity\s*:/)
  expect(attribution).toMatch(/<svg\s[^>]*v-if="shown"/s)
})

test('no layout waits for :has() to notice that a panel closed', () => {
  // WKWebView keeps the old answer: the list stayed hidden in a small window
  expect(styles).not.toMatch(/:has\(\.side-panel\)/)
})
