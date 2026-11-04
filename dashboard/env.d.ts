/// <reference types="vite/client" />

interface ImportMetaEnv {
  /** "true" to answer API requests from the mock fixtures (dev server only). */
  readonly VITE_API_MOCK?: string
  /** Prefix for API paths; empty means the same origin the dashboard is served from. */
  readonly VITE_API_BASE_URL?: string
  /** The backend's API docs page, linked from the Help page; defaults to the local backend's. */
  readonly VITE_API_DOCS_URL?: string
}

interface ImportMeta {
  readonly env: ImportMetaEnv
}
