import { expect, test } from 'vitest'
import { createMemoryHistory } from 'vue-router'

import { createAppRouter } from '../index'

async function land(path: string) {
  const router = createAppRouter(createMemoryHistory())
  await router.push(path)
  return router.currentRoute.value
}

test('the app opens on the events, and so does an address that leads nowhere', async () => {
  for (const path of ['/', '/nowhere', '/collection/nope', '/settings/nope'])
    expect((await land(path)).name, path).toBe('events')
})

test('a check of the collection and a section of the settings have their address', async () => {
  expect((await land('/collection/metadata')).params.check).toBe('metadata')
  expect((await land('/settings/backups')).params.section).toBe('backups')
  // without one, the screen itself decides what to show
  expect((await land('/collection')).name).toBe('collection')
  expect((await land('/settings')).name).toBe('settings')
})
