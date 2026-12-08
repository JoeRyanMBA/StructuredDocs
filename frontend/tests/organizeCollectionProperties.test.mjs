import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import test, { beforeEach } from 'node:test'
import { parse } from '@vue/compiler-sfc'

async function loadScript(source) {
  return import(`data:text/javascript;base64,${Buffer.from(source).toString('base64')}`)
}

const baseSource = await readFile(new URL('../src/api/base.js', import.meta.url), 'utf8')
const { apiRequest, toFriendlyAuthError } = await loadScript(baseSource.replaceAll('import.meta.env', '({})'))
globalThis.organizePropertiesTest = { apiRequest, toFriendlyAuthError }

const collectionsSource = await readFile(new URL('../src/api/collections.js', import.meta.url), 'utf8')
const { updateCollection } = await loadScript(`
  const { apiRequest } = globalThis.organizePropertiesTest;
  ${collectionsSource.replace(/^import .*$/gm, '')}
`)
let errors
Object.assign(globalThis.organizePropertiesTest, {
  updateCollection,
  toast: { error: message => errors.push(message) },
})

const organizeSource = await readFile(new URL('../src/views/Organize.vue', import.meta.url), 'utf8')
const { descriptor } = parse(organizeSource)
const { default: organize } = await loadScript(`
  const CollectionTree = {}, TopicItem = {}, draggable = {}, VariableSelectionModal = {},
    TagEditor = {}, OrganizeTopicNode = {}, CollectionTopicPane = {},
    TopicTreeTransferModal = {}, HelpIcon = {};
  const { updateCollection, toFriendlyAuthError, toast } = globalThis.organizePropertiesTest;
  ${descriptor.script.content.replace(/^import .*$/gm, '')}
`)

beforeEach(t => {
  const originalFetch = globalThis.fetch
  const originalStorage = globalThis.localStorage
  t.after(() => {
    globalThis.fetch = originalFetch
    if (originalStorage === undefined) delete globalThis.localStorage
    else globalThis.localStorage = originalStorage
  })
  const storage = new Map([
    ['access_token', 'old.access.token'],
    ['refresh_token', 'refresh.token.value'],
  ])
  globalThis.localStorage = {
    getItem: key => storage.get(key) ?? null,
    setItem: (key, value) => storage.set(key, value),
    removeItem: key => storage.delete(key),
  }
  errors = []
})

function saveProperty(property, value) {
  return organize.methods.saveCollectionProperty.call({
    currentCollection: { id: 6, [property]: value },
  }, property)
}

test('property saves send authenticated PUT requests with the correct field names', async () => {
  const requests = []
  globalThis.fetch = async (url, options) => {
    requests.push({ url, options })
    return Response.json({ id: 6 })
  }
  for (const [property, value, payload] of [
    ['name', 'Updated name', { name: 'Updated name' }],
    ['form_number', 'COL-6', { form_number: 'COL-6' }],
    ['description', '', { description: '' }],
    ['projectId', '3', { project_id: 3 }],
    ['projectId', '', { project_id: null }],
  ]) {
    await saveProperty(property, value)
    const { url, options } = requests.at(-1)
    assert.equal(url, '/api/collections/6')
    assert.equal(options.method, 'PUT')
    assert.equal(options.headers.Authorization, 'Bearer old.access.token')
    assert.equal(options.headers['Content-Type'], 'application/json')
    assert.deepEqual(JSON.parse(options.body), payload)
  }
  assert.deepEqual(errors, [])
})

test('an expired access token is refreshed and the property save is retried', async () => {
  const requests = []
  globalThis.fetch = async (url, options) => {
    requests.push({ url, options })
    if (requests.length === 1) return Response.json({ msg: 'Token has expired' }, { status: 401 })
    if (requests.length === 2) return Response.json({ access_token: 'new.access.token' })
    return Response.json({ id: 6, name: 'Updated name' })
  }
  await saveProperty('name', 'Updated name')
  assert.equal(requests.length, 3)
  assert.equal(requests[1].url, '/api/users/refresh')
  assert.equal(requests[1].options.headers.Authorization, 'Bearer refresh.token.value')
  assert.equal(requests[2].options.headers.Authorization, 'Bearer new.access.token')
  assert.equal(requests[2].options.body, requests[0].options.body)
  assert.deepEqual(errors, [])
})

test('failed property saves show the backend validation reason', async () => {
  globalThis.fetch = async () => Response.json(
    { error: 'Collection ID "COL-6" already exists' }, { status: 400 },
  )
  await saveProperty('form_number', 'COL-6')
  assert.deepEqual(errors, ['Collection ID "COL-6" already exists'])
})

test('failed session refresh prompts the user to sign in again', async () => {
  globalThis.fetch = async () => Response.json({ msg: 'Token has expired' }, { status: 401 })
  await saveProperty('name', 'Updated name')
  assert.deepEqual(errors, ['Your session has expired. Please sign in again.'])
  assert.equal(globalThis.localStorage.getItem('access_token'), null)
})
