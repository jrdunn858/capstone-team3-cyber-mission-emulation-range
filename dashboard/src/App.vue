<script setup lang="ts">
import Menubar from 'primevue/menubar'
import Tag from 'primevue/tag'

import { isMockMode } from '@/api/client'

const items = [
  { label: 'Runs', icon: 'pi pi-list', route: '/runs' },
  { label: 'New scenario', icon: 'pi pi-plus', route: '/scenarios/new' },
]
</script>

<template>
  <Menubar :model="items">
    <template #start>
      <span class="app-title">OCMER</span>
    </template>
    <!-- Render menu items as router links so navigation stays in the app. -->
    <template #item="{ item, props }">
      <RouterLink v-slot="{ href, navigate }" :to="item.route" custom>
        <a :href="href" v-bind="props.action" @click="navigate">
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

.page {
  padding: 1rem 1.5rem;
}
</style>
