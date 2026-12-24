/* A screen reader only speaks what changes in a live region that was already
   there: this one always is (App.vue), whatever the screen that has something to
   say. An error has its own role, alert, that needs none. */

import { nextTick, ref } from 'vue'

export const announcement = ref('')

export async function announce(text: string) {
  announcement.value = '' // the same sentence twice is said twice
  await nextTick()
  announcement.value = text
}
