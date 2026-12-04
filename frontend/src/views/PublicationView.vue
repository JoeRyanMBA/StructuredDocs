<template>
  <div class="publication-view">

    <div v-if="loading" class="loading">Loading publication…</div>
    <div v-else-if="error" class="error">{{ error }}</div>
    <div v-else-if="pub" class="pub-wrapper">

      <!-- Header -->
      <div class="pub-header">
        <h2>{{ pub.title }} <HelpIcon feature="publish.view" /></h2>
        <p v-if="pub.description" class="description">{{ pub.description }}</p>
      </div>

      <section class="public-hosting-panel" aria-labelledby="public-hosting-heading">
        <div class="public-hosting-heading">
          <div>
            <h3 id="public-hosting-heading">Public hosting</h3>
            <p v-if="pub.is_public" class="hosting-status hosting-status-public">This publication is publicly available.</p>
            <p v-else class="hosting-status">Private — public links are not active.</p>
          </div>
          <label class="hosting-toggle">
            <input v-model="hostingEnabled" type="checkbox" :disabled="hostingSaving || !isAdmin" />
            Enable public hosting
          </label>
        </div>

        <p v-if="hostingEnabled" class="hosting-warning">
          Enabling public hosting makes this publication's published HTML and PDF available without signing in.
        </p>
        <p v-else class="hosting-warning">
          Saving while this is off disables public access. The saved slug is retained.
        </p>

        <label class="slug-field" for="public-hosting-slug">
          <span>Public slug</span>
          <input
            id="public-hosting-slug"
            v-model="hostingSlug"
            type="text"
            placeholder="publication-name"
            autocomplete="off"
            spellcheck="false"
            :disabled="hostingSaving || !isAdmin"
            @input="normalizeHostingSlugInput"
            @blur="normalizeHostingSlug"
          />
          <small>Lowercase letters, numbers, and hyphens. The server validates the final value.</small>
        </label>

        <div v-if="hostingError" class="hosting-message hosting-error" role="alert">{{ hostingError }}</div>
        <div v-if="hostingSuccess" class="hosting-message hosting-success" role="status">{{ hostingSuccess }}</div>
        <p v-if="!isAdmin">Only administrators can change public hosting settings.</p>

        <button
          type="button"
          class="btn btn-primary"
          :disabled="hostingSaving || !isAdmin"
          @click="savePublicHosting"
        >
          {{ hostingSaving ? 'Saving…' : 'Save public settings' }}
        </button>

        <div v-if="pub.is_public" class="public-links">
          <h4>Public links</h4>
          <div v-if="publicHtmlUrl" class="public-link-row">
            <span class="public-link-type">HTML</span>
            <a :href="publicHtmlUrl" target="_blank" rel="noopener noreferrer">{{ publicHtmlUrl }}</a>
            <button type="button" @click="copyPublicLink(publicHtmlUrl, 'HTML')">
              {{ copiedLinkType === 'HTML' ? 'Copied' : 'Copy' }}
            </button>
          </div>
          <div v-if="publicPdfUrl" class="public-link-row">
            <span class="public-link-type">PDF</span>
            <a :href="publicPdfUrl" target="_blank" rel="noopener noreferrer">{{ publicPdfUrl }}</a>
            <button type="button" @click="copyPublicLink(publicPdfUrl, 'PDF')">
              {{ copiedLinkType === 'PDF' ? 'Copied' : 'Copy' }}
            </button>
          </div>
        </div>
      </section>

      <!-- Two-panel layout -->
      <div class="pub-body">

        <!-- Left: navigable tree -->
        <aside class="pub-sidebar">
          <div class="sidebar-heading">Topics</div>
          <div class="sidebar-scroll">
            <PublicationNodeView
              :nodes="tree"
              :selected-id="selectedNode && selectedNode.id"
              @select="selectNode"
            />
            <div v-if="!tree.length" class="no-content-hint">No topics in this publication.</div>
          </div>
        </aside>

        <!-- Right: content panel -->
        <main class="pub-content">
          <div v-if="selectedNode" class="content-inner">
            <h3 class="content-title">{{ selectedNode.title }}</h3>
            <!-- eslint-disable-next-line vue/no-v-html -->
            <div v-if="previewLoading" class="content-body" role="status">Rendering preview...</div>
            <div v-else-if="previewError" class="content-body preview-error" role="alert">
              {{ previewError }}
              <button type="button" @click="renderSelectedContent">Retry</button>
            </div>
            <div v-else class="content-body" v-html="renderedContent"></div>
          </div>
          <div v-else class="content-empty">
            Select a topic from the list to preview its content.
          </div>
        </main>
      </div>

      <!-- Audience tag selector -->
      <div class="audience-bar">
        <label class="audience-label">🎯 Audience Tags:</label>
        <div class="tag-checkboxes">
          <label v-for="tag in allTags" :key="tag.id" class="tag-check">
            <input type="checkbox" :value="tag.id" v-model="selectedTagIds" />
            {{ tag.name }}
          </label>
          <span v-if="allTags.length === 0" class="no-tags-hint">No tags defined yet.</span>
        </div>
        <span class="audience-hint">The topic preview shows all topics and matching snippets. Exports and the mobile KB preview include tagged topics and snippets only when they match a selected audience; untagged content is always included.</span>
      </div>

      <div class="actions">
        <button @click="downloadPDF">Download PDF</button>
        <button @click="exportMobileKB" class="mobile-kb-btn">📱 Export Mobile Knowledge Base</button>
        <button @click="previewMobileKB"><i class="bi bi-zoom-in" aria-hidden="true"></i> Preview Mobile KB</button>
      </div>

    </div>
    <div v-else class="empty">Publication not found.</div>
  </div>
</template>

<script>
import { apiGet } from '@/api/base'
import { getSnippet } from '@/api/snippets'
import { downloadMobileKnowledgeBase, downloadPublicationPdf, getPublication, previewMobileKnowledgeBase, updatePublicHosting } from '@/api/publications'
import PublicationNodeView from '@/components/PublicationNodeView.vue'
import { renderCollectionTopic } from '@/utils/collectionPreview'
import { sanitizeHtml } from '@/utils/sanitize'
import { store } from '@/store'

export default {
  name: 'PublicationView',
  components: { PublicationNodeView },
  props: {
    id: { type: [String, Number], required: true }
  },
  data() {
    return {
      pub:            null,
      tree:           [],
      selectedNode:   null,
      loading:        true,
      error:          null,
      allTags:        [],
      selectedTagIds: [],
      renderedContent: '',
      previewLoading: false,
      previewError: null,
      previewRequestId: 0,
      hostingEnabled: false,
      hostingSlug: '',
      hostingSaving: false,
      hostingError: null,
      hostingSuccess: null,
      copiedLinkType: null
    }
  },
  computed: {
    isAdmin() {
      return store.user?.role === 'admin'
    },
    publicHtmlUrl() {
      return this.canonicalPublicUrl(this.pub?.public_html_url || this.pub?.public_url)
    },
    publicPdfUrl() {
      return this.canonicalPublicUrl(this.pub?.public_pdf_url)
    }
  },
  watch: {
    selectedTagIds: {
      deep: true,
      handler() {
        this.renderSelectedContent()
      }
    }
  },
  async created() {
    const rawTagIds = this.$route.query.tag_ids || []
    this.selectedTagIds = (Array.isArray(rawTagIds) ? rawTagIds : [rawTagIds]).map(Number).filter(Number.isFinite)
    try {
      const [json, tagsData] = await Promise.all([
        getPublication(this.id),
        apiGet('/api/tags/')
      ])
      this.pub = json
      this.tree = Array.isArray(json.tree) ? json.tree : []
      this.hostingEnabled = Boolean(json.is_public)
      this.hostingSlug = this.normalizePublicSlug(json.public_slug || '')
      // Auto-select the first topic so the panel is never empty
      if (this.tree.length) this._autoSelectFirst(this.tree)
      this.allTags = Array.isArray(tagsData) ? tagsData : (tagsData.tags || [])
      await this.renderSelectedContent()
    } catch (err) {
      console.error('Error loading publication:', err)
      this.error = 'Failed to load publication'
    } finally {
      this.loading = false
    }
  },
  beforeUnmount() {
    this.previewRequestId++
  },
  methods: {
    normalizePublicSlug(value) {
      return String(value || '')
        .normalize('NFKD')
        .replace(/[\u0300-\u036f]/g, '')
        .toLowerCase()
        .replace(/[^a-z0-9]+/g, '-')
        .replace(/^-+|-+$/g, '')
    },
    normalizeHostingSlugInput(event) {
      this.hostingSlug = String(event?.target?.value || this.hostingSlug)
        .normalize('NFKD')
        .replace(/[\u0300-\u036f]/g, '')
        .toLowerCase()
        .replace(/[^a-z0-9-]+/g, '-')
        .replace(/-+/g, '-')
        .replace(/^-+/, '')
      this.hostingError = null
      this.hostingSuccess = null
    },
    normalizeHostingSlug() {
      this.hostingSlug = this.normalizePublicSlug(this.hostingSlug)
    },
    canonicalPublicUrl(path) {
      if (!path || typeof window === 'undefined') return ''
      if (/^https?:\/\//i.test(path)) return path
      return `${window.location.origin}${path.startsWith('/') ? '' : '/'}${path}`
    },
    async savePublicHosting() {
      this.hostingSaving = true
      this.hostingError = null
      this.hostingSuccess = null
      this.copiedLinkType = null

      const payload = { is_public: this.hostingEnabled }
      // Omitting the slug while disabling is intentional: it preserves the
      // publication's saved slug for a future re-enable.
      if (this.hostingEnabled) {
        this.normalizeHostingSlug()
        payload.public_slug = this.hostingSlug
      }

      try {
        const updated = await updatePublicHosting(this.id, payload)
        this.pub = { ...this.pub, ...updated }
        this.hostingEnabled = Boolean(updated.is_public)
        this.hostingSlug = this.normalizePublicSlug(updated.public_slug || this.hostingSlug)
        this.hostingSuccess = updated.is_public
          ? 'Public hosting settings saved.'
          : 'Public hosting disabled. The slug has been retained.'
      } catch (err) {
        console.error('Failed to update public hosting:', err)
        this.hostingError = err?.status === 409
          ? (err.message || 'Public slug is already in use. Choose another slug.')
          : (err?.message || 'Failed to save public hosting settings')
      } finally {
        this.hostingSaving = false
      }
    },
    async copyPublicLink(url, type) {
      try {
        await navigator.clipboard.writeText(url)
        this.copiedLinkType = type
      } catch (err) {
        console.error('Failed to copy public link:', err)
        this.hostingError = 'Could not copy the link. Copy it from the address shown above.'
      }
    },
    _autoSelectFirst(nodes) {
      if (!nodes || !nodes.length) return
      this.selectedNode = nodes[0]
    },
    selectNode(node) {
      this.selectedNode = node
      this.renderSelectedContent()
    },
    async renderSelectedContent() {
      const requestId = ++this.previewRequestId
      this.previewError = null
      if (!this.selectedNode?.content) {
        this.renderedContent = ''
        this.previewLoading = false
        return
      }

      this.previewLoading = true
      try {
        const html = await renderCollectionTopic(this.selectedNode.content, {
          document,
          getSnippet,
          tagIds: this.selectedTagIds,
          sanitize: sanitizeHtml
        })
        if (requestId === this.previewRequestId) this.renderedContent = html
      } catch (err) {
        if (requestId === this.previewRequestId) {
          this.renderedContent = ''
          this.previewError = err.message || 'Failed to render topic preview'
        }
      } finally {
        if (requestId === this.previewRequestId) this.previewLoading = false
      }
    },
    _tagParams() {
      return this.selectedTagIds.map(id => `tag_ids=${id}`).join('&')
    },
    async downloadPDF() {
      try {
        await downloadPublicationPdf(this.id, `${this.pub?.title || 'publication'}.pdf`, this.selectedTagIds)
      } catch (e) {
        console.error('PDF export failed:', e)
        this.error = e.message || 'Failed to export PDF'
      }
    },
    async exportMobileKB() {
      try {
        await downloadMobileKnowledgeBase(this.id, `${this.pub?.title || 'publication'}_mobile_kb.html`, this.selectedTagIds)
      } catch (e) {
        console.error('Mobile KB export failed:', e)
        this.error = e.message || 'Failed to export mobile knowledge base'
      }
    },
    async previewMobileKB() {
      try {
        await previewMobileKnowledgeBase(this.id, this.selectedTagIds)
      } catch (e) {
        console.error('Mobile KB preview failed:', e)
        this.error = e.message || 'Failed to preview mobile knowledge base'
      }
    }
  }
}
</script>

<style scoped>
.publication-view {
  margin: 0 auto;
}

.pub-header {
  margin-bottom: 1.25rem;
}

.pub-header h2 {
  margin: 0 0 0.25rem;
}

.description {
  color: var(--text-secondary-cool-gray);
  font-style: italic;
  margin: 0;
  line-height: 1.5;
}

.public-hosting-panel {
  margin-bottom: 1.5rem;
  padding: 1rem;
  border: 1px solid #d8dee8;
  border-radius: 8px;
  background: #f8fafc;
}

.public-hosting-heading {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 1rem;
}

.public-hosting-heading h3 {
  margin: 0;
  font-size: 1.1rem;
}

.hosting-status {
  margin: 0.25rem 0 0;
  color: #68717d;
}

.hosting-status-public {
  color: #176b3a;
  font-weight: 600;
}

.hosting-toggle {
  display: flex;
  align-items: center;
  gap: 0.5rem;
  font-weight: 600;
  cursor: pointer;
}

.hosting-warning {
  margin: 0.9rem 0;
  padding: 0.65rem 0.75rem;
  border-left: 3px solid #d08a00;
  background: #fff8e6;
  color: #664d12;
}

.slug-field {
  display: flex;
  flex-direction: column;
  gap: 0.35rem;
  max-width: 520px;
}

.slug-field > span {
  font-weight: 600;
}

.slug-field input {
  width: 100%;
  padding: 0.6rem 0.7rem;
  border: 1px solid #aeb8c4;
  border-radius: 4px;
  font: inherit;
}

.slug-field small {
  color: #68717d;
}

.hosting-message {
  margin-top: 0.75rem;
  padding: 0.6rem 0.75rem;
  border-radius: 4px;
}

.hosting-error {
  color: #8f1d1d;
  background: #fff0f0;
}

.hosting-success {
  color: #176b3a;
  background: #eaf8ef;
}

.public-hosting-panel > .btn {
  margin-top: 0.9rem;
}

.public-hosting-panel > .btn,
.public-link-row button {
  padding: 0.55rem 0.85rem;
  border: none;
  border-radius: 4px;
  color: #fff;
  background: var(--primary-deep-teal, #005b6e);
  cursor: pointer;
}

.public-hosting-panel > .btn:disabled {
  cursor: wait;
  opacity: 0.65;
}

.public-links {
  margin-top: 1.1rem;
  padding-top: 1rem;
  border-top: 1px solid #d8dee8;
}

.public-links h4 {
  margin: 0 0 0.6rem;
  font-size: 0.95rem;
}

.public-link-row {
  display: grid;
  grid-template-columns: 48px minmax(0, 1fr) auto;
  align-items: center;
  gap: 0.6rem;
  margin-top: 0.5rem;
}

.public-link-row a {
  overflow-wrap: anywhere;
}

.public-link-type {
  font-size: 0.8rem;
  font-weight: 700;
}

/* Two-panel layout */
.pub-body {
  display: flex;
  gap: 0;
  border: 1px solid var(--extended-lavender-gray, #e2e8f0);
  border-radius: 8px;
  overflow: hidden;
  min-height: 420px;
  margin-bottom: 1.5rem;
}

.pub-sidebar {
  flex: 0 0 280px;
  width: 280px;
  border-right: 1px solid var(--extended-lavender-gray, #e2e8f0);
  background: var(--bg-light-mist-gray, #f8f9fb);
  display: flex;
  flex-direction: column;
}

.sidebar-heading {
  padding: 0.65rem 0.75rem;
  font-size: 0.75rem;
  font-weight: 700;
  letter-spacing: 0.06em;
  text-transform: uppercase;
  color: var(--text-secondary-cool-gray, #718096);
  border-bottom: 1px solid var(--extended-lavender-gray, #e2e8f0);
  flex-shrink: 0;
}

.sidebar-scroll {
  flex: 1;
  overflow-y: auto;
  padding: 0.5rem 0.25rem;
}

.no-content-hint {
  padding: 1rem;
  color: var(--text-secondary-cool-gray, #718096);
  font-size: 0.85rem;
  font-style: italic;
  text-align: center;
}

/* Content panel */
.pub-content {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  background: #fff;
}

.content-inner {
  flex: 1;
  padding: 1.5rem 2rem;
  overflow-y: auto;
}

.content-title {
  margin: 0 0 1rem;
  font-size: 1.35rem;
  color: var(--text-primary-charcoal, #2d3748);
  border-bottom: 2px solid var(--primary-deep-teal, #005b6e);
  padding-bottom: 0.5rem;
}

.content-body {
  position: relative;
  isolation: isolate;
  font-size: 0.95rem;
  line-height: 1.7;
  color: var(--text-primary-charcoal, #2d3748);
}

.content-body :deep(h1),
.content-body :deep(h2),
.content-body :deep(h3),
.content-body :deep(h4) {
  margin: 1.25rem 0 0.5rem;
  color: var(--text-primary-charcoal, #2d3748);
}

.content-body :deep(p) {
  margin: 0 0 0.85rem;
}

.content-body :deep(ul),
.content-body :deep(ol) {
  padding-left: 1.5rem;
  margin-bottom: 0.85rem;
}

.content-body :deep(img) {
  max-width: 100%;
  height: auto;
  border-radius: 4px;
}

.content-body :deep(pre) {
  background: #f5f7fa;
  border-radius: 4px;
  padding: 0.75rem 1rem;
  overflow-x: auto;
}

.content-body :deep(code) {
  background: #f5f7fa;
  padding: 0.1em 0.35em;
  border-radius: 3px;
  font-size: 0.88em;
}

.content-empty {
  flex: 1;
  display: flex;
  align-items: center;
  justify-content: center;
  color: var(--text-secondary-cool-gray, #718096);
  font-style: italic;
  font-size: 0.9rem;
  padding: 2rem;
}

/* Audience bar & actions (unchanged) */
.audience-bar {
  background: #f0f4ff;
  border: 1px solid #c5d3f0;
  border-radius: 8px;
  padding: 0.75rem 1rem;
  margin-bottom: 1rem;
  display: flex;
  flex-wrap: wrap;
  align-items: flex-start;
  gap: 0.5rem;
}
.audience-label { font-weight: 600; font-size: 0.88rem; color: #205493; white-space: nowrap; padding-top: 2px; }
.tag-checkboxes { display: flex; flex-wrap: wrap; gap: 0.5rem; flex: 1; }
.tag-check {
  display: flex; align-items: center; gap: 0.3rem;
  font-size: 0.85rem; cursor: pointer; white-space: nowrap;
  background: #fff; border: 1px solid #c5d3f0; border-radius: 12px;
  padding: 0.2rem 0.6rem;
}
.tag-check input { cursor: pointer; }
.no-tags-hint  { color: #6c757d; font-size: 0.82rem; font-style: italic; }
.audience-hint { width: 100%; color: #6c757d; font-size: 0.78rem; margin-top: 0.25rem; }

.actions {
  display: flex;
  gap: 1rem;
  flex-wrap: wrap;
}

.actions button {
  padding: 0.75rem 1.25rem;
  border: none;
  background: var(--primary-deep-teal);
  color: white;
  border-radius: 4px;
  cursor: pointer;
  transition: background-color 0.2s ease;
  font-size: 0.9rem;
}

.actions button:hover { background: var(--primary-medium-teal); }

.loading, .error { margin-top: 1rem; font-size: 0.9rem; }
.error { color: var(--error-coral-red); }
.empty { color: var(--text-secondary-cool-gray); font-style: italic; text-align: center; margin-top: 2rem; }

/* Responsive: stack panels on narrow screens */
@media (max-width: 768px) {
  .pub-body { flex-direction: column; min-height: unset; }
  .pub-sidebar { flex: none; width: 100%; border-right: none; border-bottom: 1px solid var(--extended-lavender-gray, #e2e8f0); }
  .sidebar-scroll { max-height: 250px; }
  .content-inner { padding: 1rem; }
  .public-hosting-heading { flex-direction: column; }
  .public-link-row { grid-template-columns: 1fr auto; }
  .public-link-type { grid-column: 1 / -1; }
  .actions { flex-direction: column; }
  .actions button { width: 100%; }
}
</style>
