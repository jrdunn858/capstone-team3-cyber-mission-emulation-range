import { createApp } from 'vue'
import { createPinia } from 'pinia'
import PrimeVue from 'primevue/config'
import Aura from '@primeuix/themes/aura'
import 'primeicons/primeicons.css'

import App from './App.vue'
import router from './router'

const app = createApp(App)

app.use(createPinia())
app.use(router)
// PrimeVue 4 (MIT). Version 5 moved to a commercial license, so stay on 4.x.
app.use(PrimeVue, { theme: { preset: Aura } })

app.mount('#app')
