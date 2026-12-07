import DOMPurify from 'dompurify'

/**
 * Sanitize an HTML string using DOMPurify.
 * Strips script tags, event handlers, and other XSS vectors while preserving
 * legitimate formatting from TinyMCE/Quill.
 *
 * @param {string} dirty - Raw HTML string
 * @returns {string} Sanitized HTML safe for v-html
 */
export function sanitizeHtml(dirty) {
  if (!dirty) return ''
  const purifier = typeof DOMPurify.sanitize === 'function'
    ? DOMPurify
    : DOMPurify(globalThis.window)
  return purifier.sanitize(dirty, {
    USE_PROFILES: { html: true },
    FORBID_TAGS: ['script', 'iframe', 'object', 'embed', 'form'],
    FORBID_ATTR: ['onerror', 'onload', 'onclick', 'onmouseover'],
    ADD_ATTR: ['contenteditable'],
  })
}

/**
 * Return an absolute HTTP(S) URL suitable for external navigation.
 * Other schemes (notably javascript: and data:) are rejected.
 *
 * @param {unknown} value - Candidate URL
 * @returns {string} A normalized safe URL, or an empty string
 */
export function sanitizeExternalUrl(value) {
  if (typeof value !== 'string' || !value.trim()) return ''

  try {
    const url = new URL(value.trim())
    if (url.protocol !== 'http:' && url.protocol !== 'https:') return ''
    return url.href
  } catch (_error) {
    return ''
  }
}
