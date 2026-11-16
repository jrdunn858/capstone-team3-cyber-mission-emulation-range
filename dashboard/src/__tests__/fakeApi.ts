// A fake fetch for the dashboard's unit tests (task 5.6.1).
//
// The tests answer the API client's requests with this instead of a backend, so they go through the
// real client (src/api/client.ts): its URLs, its JSON handling and the ApiError it rejects with. Each
// answer is a status code and a body as the dashboard API contract (docs/api/dashboard-api.md) gives
// them, usually with the mock fixtures (src/mocks/fixtures) as data.
//
// Usage, in a test:
//   const api = fakeApi()                                       // replaces fetch until the test ends
//   api.reply('GET', '/api/runs', { status: 200, json: runs })  // answer every GET /api/runs
//   api.reply('GET', '/api/runs/run-9999', { status: 404, json: { detail: 'Run run-9999 not found' } })
//   api.reply('GET', '/api/runs', 'no answer')                  // as when the backend can't be reached
//   const release = api.hold('GET', '/api/runs', reply)         // the next GET /api/runs waits for release()
//   api.calls                                                   // every request made: method, path, body
//   api.unanswered                                              // requests the test gave no answer for
//
// vitest.config.ts restores the real fetch after each test (unstubGlobals).

import { vi } from 'vitest'

/**
 * An answer: a status code with a JSON body, or with text that isn't JSON (as a proxy's error page
 * is), or 'no answer', which makes fetch fail as it does when the server can't be reached.
 */
export type Reply = { status: number; json?: unknown; text?: string } | 'no answer'

/** One request the client made. */
export interface FakeCall {
  method: string
  path: string
  /** The JSON body it sent, or undefined. */
  body: unknown
}

export interface FakeApi {
  /** Every request made so far, in order. */
  calls: FakeCall[]
  /** Requests that had no answer set, as "GET /api/...". They get a 501, so a test can check this is empty. */
  unanswered: string[]
  /** Answer every request for this method and path with reply, from now on. */
  reply(method: string, path: string, reply: Reply): void
  /**
   * Answer the next request for this method and path with reply, but only once the returned function
   * is called. Its promise resolves once the client has the answer. Held answers are used in the order
   * they were set, before any reply().
   */
  hold(method: string, path: string, reply: Reply): () => Promise<void>
}

/** Replace fetch with a fake that answers only what the test sets. */
export function fakeApi(): FakeApi {
  const replies = new Map<string, Reply>()
  const held = new Map<string, { reply: Reply; gate: Promise<void> }[]>()
  const calls: FakeCall[] = []
  const unanswered: string[] = []

  async function fakeFetch(url: string, init?: RequestInit): Promise<Response> {
    const method = init?.method ?? 'GET'
    const key = `${method} ${url}`
    calls.push({ method, path: url, body: typeof init?.body === 'string' ? JSON.parse(init.body) : undefined })
    const next = held.get(key)?.shift()
    if (next) await next.gate
    const reply = next?.reply ?? replies.get(key)
    if (reply === undefined) {
      unanswered.push(key)
      return new Response(JSON.stringify({ detail: `No fake answer for ${key}` }), { status: 501 })
    }
    if (reply === 'no answer') throw new TypeError('Failed to fetch')
    const body = reply.text ?? (reply.json === undefined ? null : JSON.stringify(reply.json))
    return new Response(body, { status: reply.status, headers: { 'Content-Type': 'application/json' } })
  }

  vi.stubGlobal('fetch', vi.fn(fakeFetch))

  return {
    calls,
    unanswered,
    reply(method, path, reply) {
      replies.set(`${method} ${path}`, reply)
    },
    hold(method, path, reply) {
      let open!: () => void
      const gate = new Promise<void>((resolve) => (open = resolve))
      const key = `${method} ${path}`
      held.set(key, [...(held.get(key) ?? []), { reply, gate }])
      return async () => {
        open()
        await settle()
      }
    },
  }
}

/** Wait until every promise that's ready has run, e.g. until the store has handled an answer. */
export async function settle(): Promise<void> {
  for (let round = 0; round < 10; round += 1) await new Promise((resolve) => setTimeout(resolve, 0))
}
