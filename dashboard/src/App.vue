<script setup lang="ts">
import { computed } from 'vue'
import { useRoute } from 'vue-router'
import Menubar from 'primevue/menubar'
import Tag from 'primevue/tag'

import { isMockMode } from '@/api/client'

const items = [
  { label: 'Runs', icon: 'pi pi-list', route: '/runs' },
  { label: 'Scenarios', icon: 'pi pi-file', route: '/scenarios' },
  { label: 'New scenario', icon: 'pi pi-plus', route: '/scenarios/new' },
  { label: 'System', icon: 'pi pi-server', route: '/system' },
  { label: 'Help', icon: 'pi pi-question-circle', route: '/help' },
]

const route = useRoute()

/**
 * The menu item for the current page: the one whose route is the page's path or the longest start
 * of it, so Runs stays marked on a run's page and New scenario, not Scenarios, on /scenarios/new.
 */
const currentRoute = computed(
  () =>
    items
      .map((item) => item.route)
      .filter((itemRoute) => route.path === itemRoute || route.path.startsWith(`${itemRoute}/`))
      .sort((a, b) => b.length - a.length)[0],
)

function isCurrent(itemRoute: string): boolean {
  return itemRoute === currentRoute.value
}
</script>

<template>
  <Menubar :model="items">
    <template #start>
      <span class="app-title">OCMER</span>
    </template>
    <!-- Render menu items as router links so navigation stays in the app. -->
    <template #item="{ item, props }">
      <RouterLink v-slot="{ href, navigate }" :to="item.route" custom>
        <a
          :href="href"
          v-bind="props.action"
          :class="{ 'menu-current': isCurrent(item.route) }"
          :aria-current="isCurrent(item.route) ? 'page' : undefined"
          @click="navigate"
        >
          <span :class="item.icon" />
          <span>{{ item.label }}</span>
        </a>
      </RouterLink>
    </template>
    <template #end>
      <Tag v-if="isMockMode" severity="warn" value="Mock data" title="API requests are answered from src/mocks/fixtures" />
    </template>
  </Menubar>
  <main class="page">
    <RouterView />
  </main>
</template>

<style>
body {
  margin: 0;
  font-family: system-ui, sans-serif;
}

.app-title {
  font-weight: 700;
  margin-right: 1rem;
}

/* The page you're on: bolder as well as shaded, so it doesn't rely on color alone. */
.menu-current {
  font-weight: 700;
  background: var(--p-menubar-item-active-background);
  border-radius: var(--p-menubar-item-border-radius);
}

.page {
  padding: 1rem 1.5rem;
}

/* Links in pages use the theme's green: a darker shade in light mode so the text is easy to
   read on white, and the theme's primary green in dark mode. */
:root {
  --link-color: var(--p-primary-700);
}

@media (prefers-color-scheme: dark) {
  :root {
    --link-color: var(--p-primary-color);
  }
}

/* :where() gives this rule the lowest priority, so PrimeVue components keep their own link styles. */
:where(.page) a {
  color: var(--link-color);
  text-decoration: none;
}

:where(.page) a:hover {
  text-decoration: underline;
}
</style>
