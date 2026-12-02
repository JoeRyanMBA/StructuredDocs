import test from 'node:test'
import assert from 'node:assert/strict'

import {
  containsTopic,
  flattenTopicTree,
  getSelectedRootTopics,
  getTopicSubtreeDepth
} from '../src/utils/topicTreeSelection.js'

const tree = [
  {
    id: 1,
    title: 'Parent',
    children: [
      { id: 2, title: 'Child', children: [{ id: 3, title: 'Grandchild', children: [] }] }
    ]
  },
  { id: 4, title: 'Sibling', children: [] }
]

test('flattenTopicTree preserves hierarchy order and reports depth', () => {
  assert.deepEqual(
    flattenTopicTree(tree).map(({ topic, depth }) => [topic.id, depth]),
    [[1, 0], [2, 1], [3, 2], [4, 0]]
  )
})

test('getSelectedRootTopics keeps one root when ancestors and descendants are selected', () => {
  const selected = new Set([1, 2, 4])

  assert.deepEqual(
    getSelectedRootTopics(tree, selected).map(topic => topic.id),
    [1, 4]
  )
})

test('getSelectedRootTopics retains a selected child when its parent is not selected', () => {
  assert.deepEqual(
    getSelectedRootTopics(tree, new Set([2])).map(topic => topic.id),
    [2]
  )
})

test('topic subtree helpers prevent invalid nesting targets', () => {
  assert.equal(containsTopic(tree[0], 3), true)
  assert.equal(containsTopic(tree[1], 3), false)
  assert.equal(getTopicSubtreeDepth(tree[0]), 2)
})
