export function composeCanonicalTopicUrl(baseUrl, collectionId, topicId) {
  const base = String(baseUrl || '').trim().replace(/\/+$/, '')
  const collection = Number(collectionId)
  const topic = Number(topicId)

  if (!base || !Number.isInteger(collection) || collection < 1 || !Number.isInteger(topic) || topic < 1) {
    return ''
  }

  return `${base}/${collection}/${topic}.html`
}

export function parseCanonicalTopicUrl(value) {
  const match = String(value || '').match(/^(.*)\/(\d+)\/(\d+)\.html$/)
  if (!match) return null

  const baseUrl = match[1]
  const collectionId = Number(match[2])
  const topicId = Number(match[3])
  if (!baseUrl || collectionId < 1 || topicId < 1) return null

  return { baseUrl, collectionId: String(collectionId), topicId: String(topicId) }
}
