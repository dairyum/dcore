import assert from 'node:assert/strict'
import test from 'node:test'
import { watchBuild } from '../dashboard/src/liveUpdate.js'

function page(pathname = '/') {
  const state = { reloads: 0, buttons: [], listeners: {} }
  const current = 'a'.repeat(32)
  const next = 'b'.repeat(32)
  globalThis.location = { pathname, reload: () => state.reloads++ }
  Object.defineProperty(globalThis, 'navigator', { value: { onLine: true }, configurable: true })
  globalThis.document = {
    hidden: false,
    querySelector: key => key.startsWith('meta') ? { content: current } : null,
    createElement: () => ({}),
    body: { appendChild: button => state.buttons.push(button) },
    addEventListener: (key, fn) => { state.listeners[key] = fn },
    removeEventListener: key => delete state.listeners[key],
  }
  globalThis.setInterval = fn => { state.check = fn; return 1 }
  globalThis.clearInterval = () => { state.stopped = true }
  globalThis.fetch = async () => ({
    ok: true,
    text: async () => '<meta name="dcore-build" content="' + next + '">',
  })
  watchBuild()
  return state
}

test('public page refreshes when a new bundle is available', async () => {
  const state = page('/commands')
  await state.check()
  assert.equal(state.reloads, 1)
  assert.equal(state.buttons.length, 0)
  assert.equal(state.stopped, true)
})

test('waiting for backend or a visible tab does not discard the current page', async () => {
  const state = page()
  const request = globalThis.fetch
  globalThis.fetch = async () => { throw new Error('offline') }
  await state.check()
  globalThis.fetch = request
  document.hidden = true
  await state.check()
  assert.equal(state.reloads, 0)
  document.hidden = false
  await state.listeners.visibilitychange()
  assert.equal(state.reloads, 1)
})

test('editing or managing the server leaves the reload decision to the user', async () => {
  for (const path of ['/dashboard', '/server-settings', '/embed-builder', '/commands']) {
    const state = page(path)
    if (path === '/commands') state.listeners.input()
    await state.check()
    assert.equal(state.reloads, 0)
    assert.equal(state.buttons.length, 1)
    state.buttons[0].onclick()
    assert.equal(state.reloads, 1)
  }
})
