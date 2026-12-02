import { apiRequest, apiPost } from './base.js'
import axiosInstance from './axiosInstance'

export async function publishCollection(collectionId) {
  const { data } = await axiosInstance.post(`/api/collections/${collectionId}/publish`, {})
  return data
}

export function getCollectionVariablePreview(collectionId) {
  return apiPost(`/api/variables/collections/${collectionId}/preview`, {})
}

export async function getCollections() {
  try {
    console.log('🔄 Fetching collections from /api/collections')
    const data = await apiRequest('/api/collections')
    console.log('✅ Collections data:', data)
    return data
  } catch (error) {
    console.error('🚨 Error in getCollections:', error)
    return []
  }
}

export async function getCollection(id) {
  return apiRequest(`/api/collections/${id}`)
}

export async function saveCollections(tree) {
  return apiRequest('/api/collections', {
    method: 'PUT',
    body: JSON.stringify(tree)
  })
}

export async function getDocuments() {
  return apiRequest('/api/collections')
}

export async function saveDocuments(tree) {
  return apiRequest('/api/collections', {
    method: 'PUT',
    body: JSON.stringify(tree)
  })
}

export async function updateCollection(collectionId, data) {
  return apiRequest(`/api/collections/${collectionId}`, {
    method: 'PUT',
    body: JSON.stringify(data)
  })
}

export async function transferTopicTree(payload) {
  return apiRequest('/api/collections/topic-tree-transfer', {
    method: 'POST',
    body: JSON.stringify(payload)
  })
}
