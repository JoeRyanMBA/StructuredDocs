export function flattenTopicTree(topics, depth = 0) {
  return (topics || []).flatMap(topic => [
    { topic, depth },
    ...flattenTopicTree(topic.children || [], depth + 1)
  ])
}

export function containsTopic(topic, topicId) {
  if (!topic) return false
  if (topic.id === topicId) return true
  return (topic.children || []).some(child => containsTopic(child, topicId))
}

export function getSelectedRootTopics(topics, selectedIds) {
  return flattenTopicTree(topics)
    .filter(({ topic }) => selectedIds.has(topic.id))
    .filter(({ topic }, _index, selectedEntries) =>
      !selectedEntries.some(({ topic: candidate }) =>
        candidate.id !== topic.id && containsTopic(candidate, topic.id)
      )
    )
    .map(({ topic }) => topic)
}

export function getTopicSubtreeDepth(topic) {
  const children = topic?.children || []
  if (!children.length) return 0
  return 1 + Math.max(...children.map(getTopicSubtreeDepth))
}
