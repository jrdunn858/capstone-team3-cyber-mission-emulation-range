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
