// Unit tests for the run detail store (5.3.3, with the kill switch's request from 5.4.2), task 5.6.1.
// The API is a fake fetch (src/__tests__/fakeApi.ts) answering as the contract does, so these go
// through the real API client too.
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'

import { fakeApi, settle, type FakeApi } from '@/__tests__/fakeApi'
import type { AttackerEvent, RunDetail } from '@/api/types'
import run0001 from '@/mocks/fixtures/runs/run-0001.json'
import events0001 from '@/mocks/fixtures/runs/run-0001/events.json'
import run0002 from '@/mocks/fixtures/runs/run-0002.json'
import run0004 from '@/mocks/fixtures/runs/run-0004.json'
import run0005 from '@/mocks/fixtures/runs/run-0005.json'
import { useRunDetailStore } from '@/stores/runDetail'

const PASSED = run0001 as RunDetail
const FAILED = run0002 as RunDetail
const RUNNING = run0005 as RunDetail
const EVENTS = events0001 as AttackerEvent[]
/** run-0005 as it reloads after a kill: killed, with the kill record. */
const KILLED: RunDetail = {
  ...RUNNING,
  status: 'killed',
  killed_by: 'dana',
  killed_at: '2026-10-05T15:10:00Z',
  kill_reason: 'Wrong target',
  ended_at: '2026-10-05T15:10:00Z',
}
/** run-0005 still running, but another kill request is stopping it: it already has a kill record. */
const BEING_KILLED: RunDetail = { ...RUNNING, killed_by: 'sam', killed_at: '2026-10-05T15:09:58Z', kill_reason: 'Done' }

const NOT_REACHABLE = { status: 503, json: { detail: 'The database is not reachable.' } }
const ENVIRONMENT_UNREACHABLE =
  "The run's environment couldn't be reached, so the run wasn't stopped. Check that Docker is running, then try again."

let api: FakeApi

beforeEach(() => {
  setActivePinia(createPinia())
  api = fakeApi()
})

afterEach(() => {
  expect(api.unanswered).toEqual([])
})

function answerRun(run: RunDetail, events: AttackerEvent[] = []) {
  api.reply('GET', `/api/runs/${run.run_id}`, { status: 200, json: run })
  api.reply('GET', `/api/runs/${run.run_id}/events`, { status: 200, json: events })
}

/** The store showing a run and its events, as the run detail page has it. */
async function showing(run: RunDetail, events: AttackerEvent[] = []) {
  answerRun(run, events)
  const store = useRunDetailStore()
  await Promise.all([store.fetchRun(run.run_id), store.fetchEvents(run.run_id)])
  return store
}

describe('fetchRun', () => {
  it('loads the run', async () => {
    answerRun(PASSED)
    const store = useRunDetailStore()

    const loaded = store.fetchRun('run-0001')
    expect(store.loading).toBe(true)
    await loaded

    expect(store.run).toEqual(PASSED)
    expect(store.error).toBeNull()
    expect(store.notFound).toBe(false)
    expect(store.checkedAt).not.toBeNull()
    expect(store.loading).toBe(false)
  })

  it('says "not found" for an unknown run (404), rather than an error', async () => {
    api.reply('GET', '/api/runs/run-9999', { status: 404, json: { detail: 'Run run-9999 not found' } })
    const store = useRunDetailStore()

    await store.fetchRun('run-9999')

    expect(store.notFound).toBe(true)
    expect(store.error).toBeNull()
    expect(store.run).toBeNull()
    expect(store.loading).toBe(false)
  })

  it("shows the API's message for any other failure (503), not \"not found\"", async () => {
    api.reply('GET', '/api/runs/run-0001', NOT_REACHABLE)
    const store = useRunDetailStore()

    await store.fetchRun('run-0001')

    expect(store.error).toBe('The database is not reachable.')
    expect(store.notFound).toBe(false)
    expect(store.run).toBeNull()
  })

  it('says the backend is down when no answer arrives', async () => {
    api.reply('GET', '/api/runs/run-0001', 'no answer')
    const store = useRunDetailStore()

    await store.fetchRun('run-0001')

    expect(store.error).toBe(
      'Could not reach the API server. Check that the backend is running (./run-backend.ps1 starts it).',
    )
  })

  it("clears the last run, its events and its errors as soon as another run is opened", async () => {
    const store = await showing(PASSED, EVENTS)
    store.killError = 'An old kill error'
    api.hold('GET', '/api/runs/run-0002', { status: 200, json: FAILED })

    void store.fetchRun('run-0002')

    expect(store.run).toBeNull()
    expect(store.events).toEqual([])
    expect(store.killError).toBeNull()
    expect(store.error).toBeNull()
    expect(store.notFound).toBe(false)
  })

  it('clears an unknown run\'s "not found" when another run is opened', async () => {
    api.reply('GET', '/api/runs/run-9999', { status: 404, json: { detail: 'Run run-9999 not found' } })
    answerRun(PASSED)
    const store = useRunDetailStore()
    await store.fetchRun('run-9999')

    await store.fetchRun('run-0001')

    expect(store.notFound).toBe(false)
    expect(store.run).toEqual(PASSED)
  })

  it('keeps the run in place while the same run refreshes', async () => {
    const store = await showing(RUNNING)
    const release = api.hold('GET', '/api/runs/run-0005', { status: 200, json: KILLED })

    const refreshed = store.fetchRun('run-0005')
    await settle()
    expect(store.run).toEqual(RUNNING)
    expect(store.loading).toBe(true)

    await release()
    await refreshed
    expect(store.run).toEqual(KILLED)
  })

  it('ignores an older request for another run that finishes last', async () => {
    const store = useRunDetailStore()
    const releaseOlder = api.hold('GET', '/api/runs/run-0001', { status: 200, json: PASSED })
    answerRun(FAILED)
    const older = store.fetchRun('run-0001')
    await store.fetchRun('run-0002')

    await releaseOlder()
    await older

    expect(store.run).toEqual(FAILED)
    expect(store.loading).toBe(false)
  })
})

describe('fetchEvents', () => {
  it("loads the run's events, oldest first", async () => {
    answerRun(PASSED, EVENTS)
    const store = useRunDetailStore()

    await store.fetchEvents('run-0001')

    expect(store.events).toEqual(EVENTS)
    expect(store.eventsError).toBeNull()
    expect(store.eventsLoading).toBe(false)
  })

  it('sets "not found" too for an unknown run (404)', async () => {
    api.reply('GET', '/api/runs/run-9999/events', { status: 404, json: { detail: 'Run run-9999 not found' } })
    const store = useRunDetailStore()

    await store.fetchEvents('run-9999')

    expect(store.notFound).toBe(true)
    expect(store.events).toEqual([])
    expect(store.eventsError).toBe('Run run-9999 not found')
  })

  it("keeps its own error, which doesn't hide the run", async () => {
    answerRun(PASSED)
    api.reply('GET', '/api/runs/run-0001/events', NOT_REACHABLE)
    const store = useRunDetailStore()

    await Promise.all([store.fetchRun('run-0001'), store.fetchEvents('run-0001')])

    expect(store.eventsError).toBe('The database is not reachable.')
    expect(store.events).toEqual([])
    expect(store.run).toEqual(PASSED)
    expect(store.error).toBeNull()
  })
})

describe('killRun', () => {
  const KILL = ['POST', '/api/runs/run-0005/kill'] as const
  const KILLED_RESPONSE = {
    status: 202,
    json: { run_id: 'run-0005', status: 'killed', killed_by: 'dana', killed_at: '2026-10-05T15:10:00Z', kill_reason: 'Wrong target' },
  }

  /** The requests made after the kill: the reloads. */
  function reloadsAfterKill() {
    const kill = api.calls.findIndex((call) => call.method === 'POST')
    return api.calls.slice(kill + 1).map((call) => `${call.method} ${call.path}`)
  }

  it('sends the reason and the name, and leaves the name out when there is none', async () => {
    const store = await showing(RUNNING)
    api.reply(...KILL, KILLED_RESPONSE)
    answerRun(KILLED)

    await store.killRun('run-0005', 'Wrong target', 'dana')
    await store.killRun('run-0005', 'Wrong target')

    const sent = api.calls.filter((call) => call.method === 'POST').map((call) => call.body)
    expect(sent).toEqual([{ reason: 'Wrong target', requested_by: 'dana' }, { reason: 'Wrong target' }])
  })

  it('reloads the run and its events once the kill is accepted, so the page shows the kill record', async () => {
    const store = await showing(RUNNING)
    api.reply(...KILL, KILLED_RESPONSE)
    answerRun(KILLED, EVENTS)

    const accepted = await store.killRun('run-0005', 'Wrong target', 'dana')

    expect(accepted).toBe(true)
    expect(reloadsAfterKill().sort()).toEqual(['GET /api/runs/run-0005', 'GET /api/runs/run-0005/events'])
    expect(store.run).toEqual(KILLED)
    expect(store.events).toEqual(EVENTS)
    expect(store.killError).toBeNull()
    expect(store.killRequested).toBe(false)
    expect(store.killing).toBe(false)
  })

  it('marks the kill as requested when another request is still stopping the run', async () => {
    const store = await showing(RUNNING)
    api.reply(...KILL, { status: 202, json: { ...KILLED_RESPONSE.json, status: 'running', killed_by: 'sam' } })
    answerRun(BEING_KILLED)

    expect(await store.killRun('run-0005', 'Wrong target')).toBe(true)

    expect(store.killRequested).toBe(true)
  })

  it('clears "kill requested" the next time the run loads', async () => {
    const store = await showing(RUNNING)
    api.reply(...KILL, { status: 202, json: { ...KILLED_RESPONSE.json, status: 'running' } })
    answerRun(BEING_KILLED)
    await store.killRun('run-0005', 'Wrong target')
    const release = api.hold('GET', '/api/runs/run-0005', { status: 200, json: KILLED })

    const reloaded = store.fetchRun('run-0005')
    expect(store.killRequested).toBe(false)
    await release()
    await reloaded
  })

  it('stays busy until the run has reloaded, so the kill can\'t be sent twice', async () => {
    const store = await showing(RUNNING)
    api.reply(...KILL, KILLED_RESPONSE)
    api.reply('GET', '/api/runs/run-0005/events', { status: 200, json: [] })
    const release = api.hold('GET', '/api/runs/run-0005', { status: 200, json: KILLED })

    const killing = store.killRun('run-0005', 'Wrong target')
    await settle()
    expect(store.killing).toBe(true)

    await release()
    await killing
    expect(store.killing).toBe(false)
  })

  it("keeps the API's message and reloads the run when it has already finished (409)", async () => {
    const store = await showing(RUNNING)
    const detail = 'Run run-0005 is passed; only pending or running runs can be killed'
    api.reply(...KILL, { status: 409, json: { detail } })
    answerRun({ ...RUNNING, status: 'passed' })

    const accepted = await store.killRun('run-0005', 'Wrong target')

    expect(accepted).toBe(false)
    expect(store.killError).toBe(detail)
    expect(reloadsAfterKill().sort()).toEqual(['GET /api/runs/run-0005', 'GET /api/runs/run-0005/events'])
    expect(store.run?.status).toBe('passed')
  })

  it('reloads the run when it no longer exists (404), which then shows "not found"', async () => {
    const store = await showing(RUNNING)
    api.reply(...KILL, { status: 404, json: { detail: 'Run run-0005 not found' } })
    api.reply('GET', '/api/runs/run-0005', { status: 404, json: { detail: 'Run run-0005 not found' } })
    api.reply('GET', '/api/runs/run-0005/events', { status: 404, json: { detail: 'Run run-0005 not found' } })

    expect(await store.killRun('run-0005', 'Wrong target')).toBe(false)

    expect(store.killError).toBe('Run run-0005 not found')
    expect(store.notFound).toBe(true)
  })

  it("keeps the API's message and leaves the run active when its environment can't be reached (502)", async () => {
    const store = await showing(RUNNING)
    api.reply(...KILL, { status: 502, json: { detail: ENVIRONMENT_UNREACHABLE } })

    expect(await store.killRun('run-0005', 'Wrong target')).toBe(false)

    expect(store.killError).toBe(ENVIRONMENT_UNREACHABLE)
    expect(reloadsAfterKill()).toEqual([])
    expect(store.run).toEqual(RUNNING)
    expect(store.killing).toBe(false)
  })

  it('says the backend is down when no answer arrives, and leaves the run as it was', async () => {
    const store = await showing(RUNNING)
    api.reply(...KILL, 'no answer')

    expect(await store.killRun('run-0005', 'Wrong target')).toBe(false)

    expect(store.killError).toBe(
      'Could not reach the API server. Check that the backend is running (./run-backend.ps1 starts it).',
    )
    expect(reloadsAfterKill()).toEqual([])
  })

  it("shows FastAPI's field messages for an invalid request (422)", async () => {
    const store = await showing(RUNNING)
    api.reply(...KILL, {
      status: 422,
      json: { detail: [{ loc: ['body', 'reason'], msg: 'String should have at least 1 character', type: 'string_too_short' }] },
    })

    expect(await store.killRun('run-0005', ' ')).toBe(false)

    expect(store.killError).toBe('String should have at least 1 character')
  })

  it('leaves another run alone if the operator opened it while the kill was being sent', async () => {
    const store = await showing(RUNNING)
    const release = api.hold(...KILL, { status: 502, json: { detail: ENVIRONMENT_UNREACHABLE } })
    answerRun(PASSED)

    const kill = store.killRun('run-0005', 'Wrong target')
    await store.fetchRun('run-0001')
    await release()

    expect(await kill).toBe(false)
    expect(store.killError).toBeNull()
    expect(store.run).toEqual(PASSED)
  })
})
