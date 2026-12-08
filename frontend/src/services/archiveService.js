// Centralized archive service for toggling and fetching archived entities
// Supports: projects, collections, feedback, bugs

import { apiGet, apiPost } from '@/api/base'

const ENDPOINTS = {
  projects: {
    list: '/api/projects',
    toggle: id => `/api/projects/${id}/archive`,
    filterFn: items => items.filter(p => p.archived)
  },
  collections: {
    list: '/api/collections',
    toggle: id => `/api/collections/${id}/archive`,
    filterFn: items => items.filter(c => c.archived)
  },
  feedback: {
    list: '/api/feedback', // assumes ?status=archived supported or filter client side
    toggle: id => `/api/feedback/${id}/archive`,
    filterFn: items => items.filter(f => f.status === 'archived')
  },
  bugs: {
    list: '/api/feedback?type=bug',
    toggle: id => `/api/feedback/${id}/archive`,
    filterFn: items => items.filter(f => f.status === 'archived')
  }
}

export async function fetchArchived(entityType) {
  const cfg = ENDPOINTS[entityType]
  if (!cfg) throw new Error(`Unsupported entity type: ${entityType}`)
  const data = await apiGet(cfg.list)
  if (!Array.isArray(data)) return []
  return cfg.filterFn(data)
}

export async function toggleArchive(entityType, id, archived) {
  const cfg = ENDPOINTS[entityType]
  if (!cfg) throw new Error(`Unsupported entity type: ${entityType}`)
  return apiPost(cfg.toggle(id), { archived })
}

export function isEntityArchived(entityType, entity) {
  if (['projects','collections'].includes(entityType)) return !!entity.archived
  if (['feedback','bugs'].includes(entityType)) return entity.status === 'archived'
  return false
}
