import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import test from 'node:test'
import { parse } from '@vue/compiler-sfc'
import { JSDOM } from 'jsdom'

const dom = new JSDOM('<!doctype html><html><body></body></html>', { url: 'http://localhost/' })
globalThis.window = dom.window
globalThis.document = dom.window.document
globalThis.Element = dom.window.Element
globalThis.SVGElement = dom.window.SVGElement
globalThis.Node = dom.window.Node
globalThis.DOMParser = dom.window.DOMParser

const Vue = await import('vue')
const { diffWords } = await import('diff')
const { normalizeReviewHtml } = await import('../src/utils/reviewHtml.js')
const source = await readFile(new URL('../src/components/ReviewDiffEditor.vue', import.meta.url), 'utf8')
const { descriptor } = parse(source)
globalThis.reviewDiffEditorSecurityTest = { diffWords, normalizeReviewHtml }

const script = `
  const { diffWords, normalizeReviewHtml } = globalThis.reviewDiffEditorSecurityTest
  ${descriptor.script.content.replace(/^import .*$/gm, '')}
`
const { default: component } = await import(
  `data:text/javascript;base64,${Buffer.from(script).toString('base64')}`
)
component.render = Vue.compile(descriptor.template.content)
let sanitizedFragments = 0
const sanitizeHtml = component.methods.sanitizeHtml
component.methods.sanitizeHtml = function (html) {
  sanitizedFragments += 1
  return sanitizeHtml.call(this, html)
}

test('review diff sanitizes isolated HTML fragments before rendering', async () => {
  const container = document.createElement('div')
  document.body.append(container)
  const app = Vue.createApp(component, {
    originalHtml: '<p title="safe">A</p>',
    editedHtml: '<p title="<img src=x onerror=alert(1)>">A</p>',
  })

  app.mount(container)
  await Vue.nextTick()

  try {
    assert.ok(sanitizedFragments > 0)
    assert.equal(container.querySelector('[onerror]'), null)
    assert.doesNotMatch(container.innerHTML, /onerror\s*=/i)
  } finally {
    app.unmount()
    container.remove()
  }
})

test.after(() => dom.window.close())
