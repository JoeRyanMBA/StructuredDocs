import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import test from 'node:test'

const source = await readFile(new URL('../src/composables/useSessionTimeout.js', import.meta.url), 'utf8')
const nodeSource = source
  .replace("import { ref } from 'vue';", 'const ref = value => ({ value });')
  .replace("import axios from 'axios';", 'const axios = globalThis.__sessionAxios;')
  .replace("import { store } from '@/store';", 'const store = globalThis.__sessionStore;')
  .replace("import router from '@/router';", 'const router = globalThis.__sessionRouter;')
  .replace("import { API_BASE, apiRequest } from '@/api/base.js';", "const API_BASE = ''; const apiRequest = (...args) => globalThis.__sessionRequest(...args);")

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
  globalThis.__sessionRequest = async () => {}

  t.after(() => {
    delete globalThis.localStorage
    delete globalThis.document
    delete globalThis.window
    delete globalThis.__sessionAxios
    delete globalThis.__sessionStore
    delete globalThis.__sessionRouter
    delete globalThis.__sessionRequest
  })

  const moduleUrl = `data:text/javascript;base64,${Buffer.from(nodeSource).toString('base64')}#${Date.now()}`
  const { useSessionTimeout } = await import(moduleUrl)
  return { session: useSessionTimeout(), storage }
}

test('logout clears local credentials when server revocation fails', async t => {
  const { session, storage } = await loadComposable(t, [
    ['access_token', 'valid.access.token'],
    ['refresh_token', 'valid.refresh.token'],
    ['isAuthenticated', 'true'],
  ])
  globalThis.__sessionRequest = async () => {
    throw new Error('network failure')
  }
  globalThis.__sessionAxios.defaults.headers.common.Authorization = 'Bearer valid.access.token'
  const originalError = console.error
  console.error = () => {}
  t.after(() => { console.error = originalError })

  const logout = session.performLogout()

  assert.equal(storage.has('access_token'), false)
  assert.equal(storage.has('refresh_token'), false)
  assert.equal(storage.has('isAuthenticated'), false)
  assert.equal(globalThis.__sessionAxios.defaults.headers.common.Authorization, undefined)
  await logout
})

test('logout revokes sessions and clears local credentials', async t => {
  const { session, storage } = await loadComposable(t, [
    ['access_token', 'valid.access.token'],
    ['refresh_token', 'valid.refresh.token'],
  ])
  let request
  globalThis.__sessionRequest = async (...args) => {
    request = args
    assert.equal(storage.get('access_token'), 'valid.access.token')
  }
  await session.performLogout()
  assert.equal(request[0], '/api/users/logout')
  assert.equal(storage.has('access_token'), false)
  assert.equal(storage.has('refresh_token'), false)
})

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
