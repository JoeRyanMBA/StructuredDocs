import assert from 'node:assert/strict'
import test from 'node:test'
import { JSDOM } from 'jsdom'

const dom = new JSDOM('<!doctype html><html><body></body></html>', { url: 'http://localhost/' })
globalThis.window = dom.window
globalThis.document = dom.window.document
globalThis.DOMParser = dom.window.DOMParser
globalThis.Node = dom.window.Node

const { normalizeReviewHtml } = await import('../src/utils/reviewHtml.js')

test('review HTML normalization strips scripts, event handlers, and unsafe URLs', () => {
  const result = normalizeReviewHtml(
    '<p onclick="alert(1)">Safe</p><img src="x" onerror="alert(2)">'
      + '<a href="javascript:alert(3)">Unsafe link</a><script>alert(4)</script>'
  )

  assert.equal(result.includes('onclick='), false)
  assert.equal(result.includes('onerror='), false)
  assert.equal(result.includes('javascript:'), false)
  assert.equal(result.includes('<script'), false)
  assert.match(result, /Safe/)
})

test.after(() => dom.window.close())
