import assert from 'node:assert/strict'
import test from 'node:test'

import { composeCanonicalTopicUrl, parseCanonicalTopicUrl } from '../src/utils/helpLinkUrls.js'

test('composes canonical knowledge-base topic URLs from stable IDs', () => {
  assert.equal(
    composeCanonicalTopicUrl('https://example.com/user-guide/', 42, 24),
    'https://example.com/user-guide/42/24.html',
  )
})

test('rejects incomplete or invalid canonical topic URLs', () => {
  assert.equal(composeCanonicalTopicUrl('', 42, 24), '')
  assert.equal(composeCanonicalTopicUrl('https://example.com', 0, 24), '')
  assert.equal(composeCanonicalTopicUrl('https://example.com', 42, 'topic-24'), '')
})

test('parses canonical knowledge-base topic URLs', () => {
  assert.deepEqual(
    parseCanonicalTopicUrl('https://example.com/user-guide/42/24.html'),
    {
      baseUrl: 'https://example.com/user-guide',
      collectionId: '42',
      topicId: '24',
    },
  )
})

test('does not reinterpret legacy fragment URLs as canonical destinations', () => {
  assert.equal(parseCanonicalTopicUrl('https://example.com/user-guide.html#topic-24'), null)
})
