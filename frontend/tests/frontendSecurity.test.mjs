import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import test from 'node:test'
import { JSDOM } from 'jsdom'

const { window } = new JSDOM('')
globalThis.window = window
globalThis.document = window.document

const { sanitizeExternalUrl } = await import('../src/utils/sanitize.js')
const topicEditorSource = await readFile(
  new URL('../src/components/TopicEditor.vue', import.meta.url),
  'utf8',
)
const allLinksSource = await readFile(
  new URL('../src/views/AllLinksView.vue', import.meta.url),
  'utf8',
)

test('TopicEditor renders images without executable inline event handlers', () => {
  assert.doesNotMatch(topicEditorSource, /onerror\s*=\s*["']/i)
  assert.doesNotMatch(topicEditorSource, /onload\s*=\s*["']/i)
  assert.match(topicEditorSource, /@error\.capture="handlePreviewImageError"/)
  assert.match(topicEditorSource, /return sanitizeHtml\(rendered\)/)
})

test('selected Markdown is sanitized before snippet editor initialization', () => {
  assert.match(
    topicEditorSource,
    /content:\s*selectedText\s*\?\s*sanitizeHtml\(marked\.parse\(selectedText\)\)\s*:\s*''/,
  )
})

test('external link navigation accepts HTTP(S) and rejects executable schemes', () => {
  assert.equal(sanitizeExternalUrl('https://example.com/docs'), 'https://example.com/docs')
  assert.equal(sanitizeExternalUrl('http://example.com'), 'http://example.com/')
  for (const unsafe of [
    'javascript:alert(1)',
    'JaVaScRiPt:alert(1)',
    'data:text/html,<script>alert(1)</script>',
    'file:///etc/passwd',
    '/relative/path',
  ]) {
    assert.equal(sanitizeExternalUrl(unsafe), '')
  }
})

test('AllLinksView validates both anchor URLs and imperative navigation', () => {
  assert.match(allLinksSource, /:href="safeExternalUrl\(selectedLink\.url\) \|\| undefined"/)
  assert.match(allLinksSource, /const safeUrl = this\.safeExternalUrl\(link\?\.url\)/)
  assert.match(allLinksSource, /window\.open\(safeUrl, '_blank', 'noopener,noreferrer'\)/)
  assert.doesNotMatch(allLinksSource, /window\.open\(link(?:\?\.|\.)url/)
})
