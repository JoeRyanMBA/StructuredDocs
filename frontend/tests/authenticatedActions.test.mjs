import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import test, { beforeEach } from 'node:test'
import { parse } from '@vue/compiler-sfc'

async function loadModule(path, bindings = '') {
  const source = await readFile(new URL(path, import.meta.url), 'utf8')
  const script = path.endsWith('.vue') ? parse(source).descriptor.script.content : source
  const stripped = script.replace(/^import .*$/gm, '').replaceAll('import.meta.env', '({})')
  return import(`data:text/javascript;base64,${Buffer.from(`${bindings}\n${stripped}`).toString('base64')}`)
}

const base = await loadModule('../src/api/base.js')
let errors, successes
globalThis.authenticatedActionsTest = {
  ...base,
  toast: {
    error: message => errors.push(message),
    success: message => successes.push(message),
  },
}
const apiBindings = 'const { apiRequest, apiGet, apiPost, apiPut, apiDelete, toFriendlyAuthError, toast } = globalThis.authenticatedActionsTest;'
const topics = await loadModule('../src/api/topics.js', apiBindings)
globalThis.authenticatedActionsTest.duplicateTopic = topics.duplicateTopic
const bindings = `${apiBindings}\nconst { duplicateTopic } = globalThis.authenticatedActionsTest;`
const archive = await loadModule('../src/services/archiveService.js', bindings)
const components = 'const TagEditor = {}, HelpIcon = {}, RichTextEditor = {}, UsageBadge = {}, CompactToolbar = {}, IconPlus = {}, unsavedChangesGuard = {};'
const { default: links } = await loadModule('../src/views/AllLinksView.vue', `${bindings}\n${components}`)
const { default: snippets } = await loadModule('../src/views/SnippetsLibrary.vue', `${bindings}\n${components}`)
const { default: images } = await loadModule('../src/views/AllImagesView.vue', `${bindings}\n${components}`)
const { default: feedback } = await loadModule('../src/components/FloatingFeedbackWidget.vue', bindings)
const { default: metrics } = await loadModule('../src/views/PerformanceMetrics.vue', bindings)
const { default: author } = await loadModule('../src/views/AuthorDashboard.vue', `${bindings}\n${components}`)

beforeEach(t => {
  const originalFetch = globalThis.fetch
  const originalStorage = globalThis.localStorage
  const originalWindow = globalThis.window
  t.after(() => {
    globalThis.fetch = originalFetch
    if (originalStorage === undefined) delete globalThis.localStorage
    else globalThis.localStorage = originalStorage
    if (originalWindow === undefined) delete globalThis.window
    else globalThis.window = originalWindow
  })
  t.mock.method(console, 'error', () => {})
  t.mock.method(console, 'log', () => {})
  const storage = new Map([
    ['access_token', 'stored.access.token'],
    ['refresh_token', 'stored.refresh.token'],
  ])
  globalThis.localStorage = {
    getItem: key => storage.get(key) ?? null,
    setItem: (key, value) => storage.set(key, value),
    removeItem: key => storage.delete(key),
  }
  globalThis.window = { dispatchEvent() {} }
  errors = []
  successes = []
})

function linkEditor(editingLink = null) {
  return {
    editingLink,
    linkForm: { title: 'Guide', url: 'https://example.com/guide', reference_code: 'LINK-1' },
    showEditModal: true,
    closeEditModal() { this.showEditModal = false },
    loadLinks: async () => {},
  }
}

function imageGallery() {
  return {
    isAdmin: true, selectedImageIds: [3, 4], deletingSelected: false,
    showBulkDeleteConfirm: true, loadImages: async () => {},
  }
}

const actions = [
  {
    name: 'link creation',
    method: 'POST', path: '/api/links/',
    payload: { title: 'Guide', url: 'https://example.com/guide' },
    run: () => links.methods.saveLink.call(linkEditor()),
  },
  {
    name: 'link updates',
    method: 'PUT', path: '/api/links/7',
    payload: { title: 'Guide', url: 'https://example.com/guide', reference_code: 'LINK-1' },
    run: () => links.methods.saveLink.call(linkEditor({ id: 7 })),
  },
  {
    name: 'snippet link lookup',
    path: '/api/links/?search=guide%20%26%20help&include_usage=true',
    run: () => snippets.methods.fetchLinks.call({ linkSearch: 'guide & help' }),
  },
  {
    name: 'image bulk deletion',
    method: 'POST', path: '/api/images/bulk-delete', payload: { image_ids: [3, 4] },
    run: () => images.methods.confirmBulkDelete.call(imageGallery()),
  },
  {
    name: 'feedback submission',
    method: 'POST', path: '/api/feedback',
    run: () => feedback.methods.submit.call({
      message: 'Issue details', type: 'bug', page: '/author', component: '/author', contact: '',
      $refs: { modal: {} },
    }),
  },
  {
    name: 'performance metrics',
    path: '/api/metrics/',
    run: () => metrics.methods.loadMetrics.call({
      ...metrics.data(), setDefaultMetrics() { assert.fail('Successful metrics must not use fallback data') },
    }),
  },
  {
    name: 'archived entity lookup',
    path: '/api/collections',
    response: [{ id: 1, archived: true }, { id: 2, archived: false }],
    run: () => archive.fetchArchived('collections'),
  },
  {
    name: 'archive state updates',
    method: 'POST', path: '/api/projects/8/archive', payload: { archived: false },
    run: () => archive.toggleArchive('projects', 8, false),
  },
]

for (const action of actions) {
  test(`${action.name} uses the stored JWT after a reload and refreshes it when expired`, async () => {
    const hideCalls = []
    globalThis.window.bootstrap = {
      Modal: { getInstance: () => ({ hide: () => hideCalls.push(true) }) },
    }
    const requests = []
    globalThis.fetch = async (url, options) => {
      requests.push({ url, options })
      if (requests.length === 1) return Response.json({ msg: 'Token has expired' }, { status: 401 })
      if (requests.length === 2) return Response.json({ access_token: 'renewed.access.token' })
      return Response.json(action.response ?? { links: [{ id: 7 }], image_ids: [3, 4] })
    }
    await action.run()
    assert.equal(requests.length, 3)
    assert.equal(requests[0].url, action.path)
    assert.equal(requests[0].options.headers.Authorization, 'Bearer stored.access.token')
    assert.equal(requests[1].url, '/api/users/refresh')
    assert.equal(requests[1].options.headers.Authorization, 'Bearer stored.refresh.token')
    assert.equal(requests[2].url, action.path)
    assert.equal(requests[2].options.headers.Authorization, 'Bearer renewed.access.token')
    assert.equal(requests[2].options.method, action.method)
    assert.equal(requests[2].options.body, requests[0].options.body)
    assert.equal(requests[2].options.credentials, 'include')
    if (action.payload) assert.deepEqual(JSON.parse(requests[2].options.body), action.payload)
    assert.deepEqual(errors, [])
    if (action.name === 'feedback submission') {
      assert.equal(JSON.parse(requests[2].options.body).message, 'Issue details')
      assert.equal(hideCalls.length, 1)
    }
  })
}

test('failed link and image writes retain edits and selections and never report success', async () => {
  globalThis.fetch = async () => Response.json({ error: 'Write rejected' }, { status: 400 })
  const editor = linkEditor({ id: 7 })
  await links.methods.saveLink.call(editor)
  assert.equal(editor.showEditModal, true)
  assert.equal(editor.lastSavedLinkSnapshot, undefined)
  const gallery = imageGallery()
  await images.methods.confirmBulkDelete.call(gallery)
  assert.deepEqual(gallery.selectedImageIds, [3, 4])
  assert.equal(gallery.deletingSelected, false)
  assert.deepEqual(successes, [])
  assert.deepEqual(errors, ['Write rejected', 'Write rejected'])
})

test('failed snippet link lookup displays an error instead of silently leaving an empty list', async () => {
  globalThis.fetch = async () => Response.json({ error: 'Link lookup forbidden' }, { status: 403 })
  await snippets.methods.fetchLinks.call({ linkSearch: '' })
  assert.deepEqual(errors, ['Link lookup forbidden'])
})

test('successful link lookup and metrics loading use the returned data', async () => {
  globalThis.fetch = async url => Response.json(url.startsWith('/api/links/')
    ? { links: [{ id: 7, title: 'Guide' }] }
    : { database: { size: '12 MB' }, application: { content: { topics: 23 } } })
  const library = { linkSearch: '' }
  await snippets.methods.fetchLinks.call(library)
  assert.deepEqual(library.availableLinks, [{ id: 7, title: 'Guide' }])
  const dashboard = { ...metrics.data() }
  await metrics.methods.loadMetrics.call(dashboard)
  assert.equal(dashboard.metrics.database.size, '12 MB')
  assert.equal(dashboard.metrics.content.topics, 23)
  assert.equal(dashboard.loading, false)
  assert.equal(dashboard.error, '')
})

test('archive failures propagate the backend reason to callers', async () => {
  globalThis.fetch = async () => Response.json({ error: 'Archive forbidden' }, { status: 403 })
  await assert.rejects(archive.toggleArchive('collections', 6, true), /Archive forbidden/)
})

test('topic duplication copies the full source into a new draft using existing endpoints', async () => {
  const requests = []
  let reloads = 0
  globalThis.fetch = async (url, options) => {
    requests.push({ url, options })
    return Response.json(requests.length === 1
      ? { id: 9, title: 'Source', content: '<p>Full content</p>', frontmatter: 'layout: guide', status: 'published' }
      : { id: 10, status: 'draft' })
  }
  await author.methods.duplicateTopic.call({ loadMyTopics: async () => { reloads++ } }, { id: 9 })
  assert.deepEqual(requests.map(request => request.url), ['/api/topics/9', '/api/topics'])
  assert.equal(requests[1].options.method, 'POST')
  assert.deepEqual(JSON.parse(requests[1].options.body), {
    title: 'Source (Copy)', content: '<p>Full content</p>', frontmatter: 'layout: guide',
  })
  for (const request of requests) {
    assert.equal(request.options.headers.Authorization, 'Bearer stored.access.token')
  }
  assert.equal(reloads, 1)
  assert.deepEqual(errors, [])
})

test('failed source lookup does not create a duplicate topic', async () => {
  const paths = []
  globalThis.fetch = async url => {
    paths.push(url)
    return Response.json({ error: 'Source topic not found' }, { status: 404 })
  }
  await author.methods.duplicateTopic.call({ loadMyTopics: async () => assert.fail('Must not reload after failure') }, { id: 9 })
  assert.deepEqual(paths, ['/api/topics/9'])
  assert.deepEqual(errors, ['Source topic not found'])
})

test('duplicating a maximum-length topic title keeps the new title within the model limit', async () => {
  let payload
  globalThis.fetch = async (_url, options) => {
    if (options.method === 'POST') {
      payload = JSON.parse(options.body)
      return Response.json({ id: 10 })
    }
    return Response.json({ id: 9, title: 'A'.repeat(200), content: '' })
  }
  await topics.duplicateTopic(9)
  assert.equal(payload.title.length, 200)
  assert.ok(payload.title.endsWith(' (Copy)'))
})

test('failed session refresh prompts sign-in and leaves the link form open', async () => {
  globalThis.fetch = async () => Response.json({ msg: 'Token has expired' }, { status: 401 })
  const editor = linkEditor({ id: 7 })
  await links.methods.saveLink.call(editor)
  assert.equal(editor.showEditModal, true)
  assert.deepEqual(errors, ['Your session has expired. Please sign in again.'])
  assert.deepEqual(successes, [])
  assert.equal(globalThis.localStorage.getItem('access_token'), null)
})
