// Set up before every test file (vitest.config.ts, setupFiles), task 5.6.1.
//
// jsdom has no ResizeObserver, which PrimeVue's auto-resizing Textarea (the kill switch's Reason, for
// one) uses when it mounts. jsdom lays nothing out, so an observer that never reports a resize is all
// the tests need. It's assigned directly rather than with vi.stubGlobal, which vitest.config.ts undoes
// after each test.
class ResizeObserverStub {
  observe() {}
  unobserve() {}
  disconnect() {}
}

globalThis.ResizeObserver ??= ResizeObserverStub as unknown as typeof ResizeObserver

// jsdom has no matchMedia either, which PrimeVue's Select (the New scenario form's dropdowns, 5.5.2)
// uses when it mounts, to follow the screen's orientation. A query that never matches is all the
// tests need.
globalThis.matchMedia ??= ((query: string) => ({
  matches: false,
  media: query,
  onchange: null,
  addListener() {},
  removeListener() {},
  addEventListener() {},
  removeEventListener() {},
  dispatchEvent: () => false,
})) as unknown as typeof matchMedia
