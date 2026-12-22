import './styles/tokens.css'
import './styles/base.css'

import { createPinia } from 'pinia'
import { createApp } from 'vue'

import App from './App.vue'
import { i18n } from './i18n'
import { router } from './router'
import { useJobsStore } from './stores/jobs'
import { useStatusStore } from './stores/status'

const app = createApp(App).use(createPinia()).use(router).use(i18n)

useStatusStore().start()
useJobsStore().start()

app.mount('#app')
