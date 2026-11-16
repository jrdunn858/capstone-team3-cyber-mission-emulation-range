import { fileURLToPath } from 'node:url'

import { configDefaults, defineConfig, mergeConfig } from 'vitest/config'

import viteConfig from './vite.config.ts'

// Unit test settings (task 5.6.1). `npm test` runs every *.spec.ts file in a __tests__ folder under
// src, once, in jsdom (a browser page simulated in Node). It reuses the app's own settings
// (vite.config.ts), so tests resolve '@/...' and compile .vue files the same way the app does.
// https://vitest.dev/config/
export default mergeConfig(
  viteConfig,
  defineConfig({
    test: {
      environment: 'jsdom',
      root: fileURLToPath(new URL('./', import.meta.url)),
      include: ['src/**/__tests__/*.spec.ts'],
      exclude: [...configDefaults.exclude],
      // What jsdom lacks that the components need (src/__tests__/setup.ts).
      setupFiles: ['src/__tests__/setup.ts'],
      // The tests answer API requests with a fake fetch (src/__tests__/fakeApi.ts), so mock mode stays
      // off whatever .env files there are.
      env: { VITE_API_MOCK: 'false' },
      // Each test's fake fetch and spies are undone after it, so tests can't affect each other.
      unstubGlobals: true,
      restoreMocks: true,
    },
  }),
)
