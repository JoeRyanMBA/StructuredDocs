import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import test from 'node:test'

const source = await readFile(new URL('../src/composables/useSessionTimeout.js', import.meta.url), 'utf8')
const nodeSource = source
  .replace("import { ref } from 'vue';", 'const ref = value => ({ value });')
  .replace("import axios from 'axios';", 'const axios = globalThis.__sessionAxios;')
  .replace("import { store } from '@/store';", 'const store = globalThis.__sessionStore;')
  .replace("import router from '@/router';", 'const router = globalThis.__sessionRouter;')
  .replace("import { API_BASE } from '@/api/base.js';", "const API_BASE = '';")

function jwtExpiringAt(epochSeconds) {
  const payload = Buffer.from(JSON.stringify({ exp: epochSeconds })).toString('base64url')
  return `header.${payload}.signature`
}

async function loadComposable(t, entries) {
  const storage = new Map(entries)
  const listeners = new Map()

  globalThis.localStorage = {
    getItem: key => storage.get(key) ?? null,
    setItem: (key, value) => storage.set(key, value),
    removeItem: key => storage.delete(key),
  }
  globalThis.document = {
    addEventListener: (name, handler) => listeners.set(name, handler),
    removeEventListener: name => listeners.delete(name),
  }
  globalThis.window = {
    addEventListener() {},
  }
  globalThis.__sessionAxios = { defaults: { headers: { common: {} } } }
  globalThis.__sessionStore = { setUser() {} }
  globalThis.__sessionRouter = { push() {} }

  t.after(() => {
    delete globalThis.localStorage
    delete globalThis.document
    delete globalThis.window
    delete globalThis.__sessionAxios
    delete globalThis.__sessionStore
    delete globalThis.__sessionRouter
  })

  const moduleUrl = `data:text/javascript;base64,${Buffer.from(nodeSource).toString('base64')}#${Date.now()}`
  const { useSessionTimeout } = await import(moduleUrl)
  return { session: useSessionTimeout(), storage }
}

test('continuing a warning uses a still-valid access token without a network call', async t => {
  const { session } = await loadComposable(t, [
    ['access_token', jwtExpiringAt(Math.floor(Date.now() / 1000) + 60)],
    ['refresh_token', 'still.valid.refresh'],
  ])
  const originalFetch = globalThis.fetch
  let fetchCalled = false
  globalThis.fetch = async () => {
    fetchCalled = true
    throw new Error('fetch should not be called')
  }
  t.after(() => { globalThis.fetch = originalFetch })

  session.showWarning.value = true
  await session.extendSession()

  assert.equal(fetchCalled, false)
  assert.equal(session.showWarning.value, false)
  assert.equal(session.extensionPending.value, false)
  assert.equal(session.extensionError.value, '')
  session.stopWatcher()
})

test('continuing an expired access token refreshes and closes the warning', async t => {
  const { session, storage } = await loadComposable(t, [
    ['access_token', jwtExpiringAt(Math.floor(Date.now() / 1000) - 60)],
    ['refresh_token', 'still.valid.refresh'],
  ])
  const originalFetch = globalThis.fetch
  let request
  globalThis.fetch = async (url, options) => {
    request = { url, options }
    return Response.json({ access_token: 'new.access.token' })
  }
  t.after(() => { globalThis.fetch = originalFetch })

  session.showWarning.value = true
  await session.extendSession()

  assert.equal(request.url, '/api/users/refresh')
  assert.equal(request.options.headers.Authorization, 'Bearer still.valid.refresh')
  assert.equal(storage.get('access_token'), 'new.access.token')
  assert.equal(session.showWarning.value, false)
  assert.equal(session.extensionPending.value, false)
  session.stopWatcher()
})

test('the expired modal sends its primary action to sign in', async () => {
  const modal = await readFile(new URL('../src/components/SessionTimeoutModal.vue', import.meta.url), 'utf8')
  assert.match(modal, /expired \? 'Continue to Sign In'/)
  assert.match(modal, /expired \? \$emit\('logout'\) : \$emit\('extend'\)/)
})
