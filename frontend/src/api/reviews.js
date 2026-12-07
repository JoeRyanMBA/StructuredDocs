// Reviews API service
import { apiGet, apiPost } from './base.js'

async function throwApiError(res, fallbackMessage = 'Request failed') {
  const payload = await res.json().catch(() => null)
  throw new Error(payload?.error || payload?.message || res.statusText || fallbackMessage)
}

export async function getReviews() {
  return apiGet('/api/reviews/')
}

export async function getReviewTasks() {
  return apiGet('/api/reviews/tasks')
}

export async function getReviewers() {
  return apiGet('/api/reviews/reviewers')
}

export async function requestReview(reviewData) {
  return apiPost('/api/reviews/request', reviewData)
}

export async function startReview(reviewId) {
  return apiPost(`/api/reviews/${reviewId}/start`, {})
}

export async function submitReview(reviewId, reviewData) {
  return apiPost(`/api/reviews/${reviewId}/submit`, reviewData)
}

export async function getPendingReviews(reviewerId = null) {
  const url = reviewerId
    ? `/api/reviews/pending?reviewer_id=${reviewerId}`
    : '/api/reviews/pending'
  return apiGet(url)
}

export async function getMyReviews(requesterId = null) {
  const url = requesterId
    ? `/api/reviews/my-reviews?requester_id=${requesterId}`
    : '/api/reviews/my-reviews'
  return apiGet(url)
}

export async function getTopicReviews(topicId) {
  return apiGet(`/api/reviews/topic/${topicId}/reviews`)
}

export async function getReviewStats() {
  return apiGet('/api/reviews/stats')
}

export async function sendFollowUpReminder(reviewId) {
  return apiPost(`/api/reviews/${reviewId}/follow-up`, {})
}

export async function cancelReview(reviewId, payload = {}) {
  return apiPost(`/api/reviews/${reviewId}/cancel`, payload)
}

export async function reassignReview(reviewId, replacementReviewerId, payload = {}) {
  return apiPost(`/api/reviews/${reviewId}/cancel`, {
    ...payload,
    replacement_reviewer_id: replacementReviewerId,
  })
}

// --- Bulk Review (token-based, no JWT needed) ---

export async function requestBulkReview(data) {
  return apiPost('/api/reviews/bulk-request', data)
}

export async function getBulkReview(token) {
  const res = await fetch(`/api/bulk-review/${token}`)
  if (!res.ok) await throwApiError(res, 'Failed to load bulk review')
  return res.json()
}

export async function submitBulkTopicFeedback(token, reviewId, feedbackData) {
  const res = await fetch(`/api/bulk-review/${token}/review/${reviewId}/feedback`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(feedbackData)
  })
  if (!res.ok) await throwApiError(res, 'Failed to send feedback')
  return res.json()
}

export async function getBulkReviewStatus(token) {
  const res = await fetch(`/api/bulk-review/${token}/status`)
  if (!res.ok) await throwApiError(res, 'Failed to load bulk review status')
  return res.json()
}
