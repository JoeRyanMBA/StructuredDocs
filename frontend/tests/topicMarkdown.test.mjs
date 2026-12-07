import assert from 'node:assert/strict'
import test from 'node:test'
import { JSDOM } from 'jsdom'

const { window } = new JSDOM('')
globalThis.window = window
globalThis.document = window.document

const { renderTopicMarkdown } = await import('../src/utils/topicMarkdown.js')

test('renders review content as Markdown with working image elements', () => {
  const markdown = 'Select **Insert Link**. ![](/images/help.png) The link appears.'
  const html = renderTopicMarkdown(markdown)

  assert.match(html, /<strong>Insert Link<\/strong>/)
  assert.match(html, /<img src="\/images\/help\.png" alt="">/)
  assert.doesNotMatch(html, /\*\*Insert Link\*\*|!\[\]/)
})

test('renders image attributes without leaving them as visible Markdown text', () => {
  const html = renderTopicMarkdown('![Example](/images/help.png){width="4.0in"}')

  assert.match(html, /<img src="\/images\/help\.png" alt="Example">/)
  assert.doesNotMatch(html, /width=/)
})

test('sanitizes unsafe HTML from topic content', () => {
  const html = renderTopicMarkdown(
    '<img src="/images/help.png" onerror="alert(1)">\n\n' +
    '[bad](javascript:alert(1))\n\n' +
    '<script>alert(1)</script>\n\n' +
    '<iframe src="https://example.com"></iframe>'
  )

  assert.match(html, /<img src="\/images\/help\.png">/)
  assert.doesNotMatch(html, /onerror/)
  assert.doesNotMatch(html, /javascript:/)
  assert.doesNotMatch(html, /<script|<iframe/)
})

test('sanitizes encoded unsafe URLs', () => {
  const html = renderTopicMarkdown(
    '<a href="jav&#x61;script:alert(1)">bad</a>\n\n[also bad](jav&#x61;script:alert(1))'
  )

  assert.doesNotMatch(html, /javascript:|jav&#x61;script:/i)
})

test('preserves safe links and images', () => {
  const html = renderTopicMarkdown(
    '[external](https://example.com/docs) [section](#overview) ' +
    '![Example](/images/help.png)'
  )

  assert.match(html, /href="https:\/\/example\.com\/docs"/)
  assert.match(html, /href="#overview"/)
  assert.match(html, /<img src="\/images\/help\.png" alt="Example">/)
})
