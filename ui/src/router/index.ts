/* Four places and the settings. Events is the home: it is where the app is
   used most, by far. Unknown addresses land there too. */

import {
  createRouter,
  createWebHashHistory,
  type Router,
  type RouterHistory,
} from 'vue-router'

import CollectionScreen from '../screens/CollectionScreen.vue'
import EventsScreen from '../screens/EventsScreen.vue'
import LibraryScreen from '../screens/LibraryScreen.vue'
import PerformancesScreen from '../screens/PerformancesScreen.vue'
import SettingsScreen from '../screens/SettingsScreen.vue'

export const COLLECTION_CHECKS = ['duplicates', 'missing', 'untagged', 'metadata'] as const
export type CollectionCheck = (typeof COLLECTION_CHECKS)[number]

export const SETTINGS_SECTIONS = ['accounts', 'folders', 'backups', 'general'] as const
export type SettingsSection = (typeof SETTINGS_SECTIONS)[number]

export function createAppRouter(history: RouterHistory = createWebHashHistory()): Router {
  return createRouter({
    history,
    routes: [
      { path: '/events', name: 'events', component: EventsScreen },
      { path: '/performances', name: 'performances', component: PerformancesScreen },
      { path: '/library', name: 'library', component: LibraryScreen },
      {
        path: `/collection/:check(${COLLECTION_CHECKS.join('|')})?`,
        name: 'collection',
        component: CollectionScreen,
        props: true,
      },
      {
        path: `/settings/:section(${SETTINGS_SECTIONS.join('|')})?`,
        name: 'settings',
        component: SettingsScreen,
        props: true,
      },
      { path: '/:pathMatch(.*)*', redirect: '/events' },
    ],
  })
}

export const router = createAppRouter()
