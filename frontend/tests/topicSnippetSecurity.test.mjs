import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import test from 'node:test'
import { JSDOM } from 'jsdom'
import createDOMPurify from 'dompurify'
import { marked } from 'marked'

const source = await readFile(new URL('../src/components/TopicEditor.vue', import.meta.url), 'utf8')
const start = source.indexOf('    _buildSnippetPlaceholder(snippet) {')
const end = source.indexOf('\n    openCreateSnippet()', start)
const method = source.slice(start, end).trim().replace(/,\s*$/, '')
const { document } = new JSDOM('').window
const sanitizeHtml = html => createDOMPurify(document.defaultView).sanitize(html)
const build = new Function('document', 'sanitizeHtml', 'marked', `return ({${method}})._buildSnippetPlaceholder`)(
  document, sanitizeHtml, marked,
)

test('snippet placeholders escape metadata and sanitize rendered content', () => {
  const html = build({
    id: '1" onmouseover="alert(1)',
    title: '<img src=x onerror=alert(1)>',
    tags: [{ id: '2" onclick="alert(1)', name: '<svg onload=alert(1)>' }],
    content: '<p>Safe</p><img src=x onerror=alert(1)><script>alert(1)</script>',
  })
  const wrapper = document.createElement('div')
  wrapper.innerHTML = html
  assert.equal(wrapper.querySelector('.sd-snippet-ref').dataset.snippetId, '1" onmouseover="alert(1)')
  assert.match(wrapper.textContent, /<img src=x onerror=alert\(1\)>/)
  assert.match(wrapper.textContent, /<svg onload=alert\(1\)>/)
  assert.equal(wrapper.querySelectorAll('script, svg, [onerror], [onclick], [onmouseover]').length, 0)
  assert.match(wrapper.textContent, /Safe/)
})
