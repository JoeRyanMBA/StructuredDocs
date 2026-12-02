<template>
  <div class="button-catalog">
    <div class="dashboard-header">
      <h1>Button Catalog</h1>
      <p class="subtitle">Canonical button reference using the centralized styles in src/assets/style.css</p>
    </div>

    <div class="section-card">
      <div class="catalog-controls">
        <input v-model="filter" class="filter-input" placeholder="Filter by name or usage..." />
      </div>

      <div class="table-wrapper">
        <table class="catalog-table">
          <thead>
            <tr>
              <th style="width: 240px">Example</th>
              <th>Name</th>
              <th style="width: 160px">Recently standardized</th>
              <th>Classes</th>
              <th>Stylesheet</th>
              <th>Where used</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="row in filteredRows" :key="row.name">
              <td>
                <component
                  :is="row.exampleTag"
                  v-bind="row.exampleBind"
                  :class="row.exampleClasses || row.classes"
                >
                  <template #default>
                    <template v-if="row.exampleRender === 'IconPlus'">
                      <div class="iconplus-preview-icon">
                        <IconPlus size="28" />
                      </div>
                      <div class="iconplus-preview-content">
                        <h3>{{ row.text }}</h3>
                        <p>Standardized create quick action with IconPlus</p>
                      </div>
                    </template>
                    <template v-else-if="row.exampleRender === 'Segmented'">
                      <div class="segmented-control segmented-preview" role="group" aria-label="Segmented control preview">
                        <button type="button" class="segmented-btn btn-primary active">Visual</button>
                        <button type="button" class="segmented-btn btn-secondary">Markdown</button>
                      </div>
                    </template>
                    <template v-else-if="row.exampleRender === 'ButtonGroupEqual'">
                      <div class="button-group equal-width group-preview" role="group" aria-label="Equal width button group preview">
                        <button type="button" class="btn btn-secondary btn-sm">Cancel</button>
                        <button type="button" class="btn btn-primary btn-sm">Save</button>
                      </div>
                    </template>
                    <template v-else-if="row.icon">
                      <i :class="row.icon" />
                      <span v-if="row.text">{{ row.text }}</span>
                    </template>
                    <template v-else>
                      {{ row.text }}
                    </template>
                  </template>
                </component>
              </td>
              <td>{{ row.name }}</td>
              <td>
                <span v-if="isRecentlyStandardized(row)" class="recent-badge">Recently standardized</span>
                <span v-else class="recent-badge recent-badge--muted">Established</span>
              </td>
              <td><code>{{ row.classes }}</code></td>
              <td>{{ row.stylesheet }}</td>
              <td>
                <ul>
                  <li v-for="(loc, i) in row.usedIn" :key="i">{{ loc }}</li>
                </ul>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>

    <div class="section-card mt-8">
      <h2>Notes</h2>
      <ul>
        <li>All buttons should use variables defined in <code>src/assets/style.css</code>.</li>
        <li>Avoid local overrides except for page-specific layouts.</li>
        <li>Primary and secondary actions retain their palette when pressed or disabled; disabled actions use reduced opacity.</li>
      </ul>
    </div>
  </div>
</template>

<script>
import IconPlus from '@/components/icons/IconPlus.vue'
export default {
  name: 'ButtonCatalog',
  components: { IconPlus },
  data() {
    return {
      filter: '',
      recentlyStandardizedNames: [
        'Deactivate',
        'Warning',
        'Segmented Control',
        'Button Group (equal width)',
        'Quick Action: Create',
        'Small Primary',
        'Small Secondary'
      ],
      rows: [
        {
          name: 'Primary',
          classes: 'btn btn-primary',
          text: 'Primary',
          icon: 'bi bi-check-lg',
          stylesheet: 'assets/style.css (.btn, .btn-primary)',
          usedIn: [
            'TopicsListView.vue (Search button)',
            'AllLinksView.vue (Create First Link)',
            'AllImagesView.vue (Refresh, Copy in modal)',
            'AllTasksView.vue (Create Task)'
          ],
          exampleTag: 'button',
          exampleBind: { type: 'button' }
        },
        {
          name: 'Secondary',
          classes: 'btn btn-secondary',
          text: 'Secondary',
          icon: 'bi bi-sliders',
          stylesheet: 'assets/style.css (.btn-secondary)',
          usedIn: [
            'TopicsListView.vue (Clear Filters, bulk actions)',
            'AllLinksView.vue (Clear Filters, Close modal)',
            'AuthorDashboard.vue (Clear Filters)'
          ],
          exampleTag: 'button',
          exampleBind: { type: 'button' }
        },
        {
          name: 'Danger',
          classes: 'btn btn-danger',
          text: 'Delete',
          icon: 'bi bi-trash',
          stylesheet: 'assets/style.css (.btn-danger)',
          usedIn: [
            'TopicsListView.vue (Bulk delete)',
            'AllMilestonesView.vue (Delete)',
            'AllTagsView.vue (Delete)'
          ],
          exampleTag: 'button',
          exampleBind: { type: 'button' }
        },
        {
          name: 'Deactivate',
          classes: 'btn-icon btn-deactivate',
          text: '',
          icon: 'bi bi-pause-fill',
          stylesheet: 'assets/style.css (.btn-deactivate)',
          usedIn: [
            'UserManagement.vue (deactivate user)',
            'NotificationManagement.vue (deactivate notification)'
          ],
          exampleTag: 'button',
          exampleClasses: 'btn-icon btn-deactivate',
          exampleBind: { type: 'button', title: 'Deactivate', 'aria-label': 'Deactivate' }
        },
        {
          name: 'Info',
          classes: 'btn btn-info',
          text: 'Info',
          icon: 'bi bi-info-circle',
          stylesheet: 'assets/style.css (.btn-info)',
          usedIn: [
            'ReviewPortal.vue (Preview Changes)'
          ],
          exampleTag: 'button',
          exampleBind: { type: 'button' }
        },
        {
          name: 'Warning',
          classes: 'btn btn-warning',
          text: 'Archive',
          icon: 'bi bi-archive',
          stylesheet: 'assets/style.css (.btn-warning)',
          usedIn: [
            'ArchiveToggleButton.vue (archive actions)',
            'Admin/archive management flows'
          ],
          exampleTag: 'button',
          exampleBind: { type: 'button' }
        },
        {
          name: 'Success',
          classes: 'btn btn-success',
          text: 'Save',
          icon: 'bi bi-check-lg',
          stylesheet: 'assets/style.css (.btn-success)',
          usedIn: [
            'ReviewPortal.vue (Send Review)'
          ],
          exampleTag: 'button',
          exampleBind: { type: 'button' }
        },
        {
          name: 'Outline',
          classes: 'btn btn-outline',
          text: 'Preview',
          icon: 'bi bi-zoom-in',
          stylesheet: 'assets/style.css (.btn-outline)',
          usedIn: [
            'ReviewPortal.vue (Preview Changes)'
          ],
          exampleTag: 'button',
          exampleBind: { type: 'button' }
        },
        {
          name: 'Small Primary',
          classes: 'btn btn-primary btn-sm',
          text: 'Search',
          icon: 'bi bi-search',
          stylesheet: 'assets/style.css (.btn-sm + .btn-primary)',
          usedIn: [
            'TopicsListView.vue (Search)',
            'AllTagsView.vue (Apply Filters)',
            'AllMilestonesView.vue (Apply Filters)'
          ],
          exampleTag: 'button',
          exampleBind: { type: 'button' }
        },
        {
          name: 'Small Secondary',
          classes: 'btn btn-secondary btn-sm',
          text: 'Clear',
          icon: 'bi bi-eraser',
          stylesheet: 'assets/style.css (.btn-sm + .btn-secondary)',
          usedIn: [
            'TopicsListView.vue (Clear Filters)',
            'AllLinksView.vue (Clear Filters)',
            'AllImagesView.vue (Clear Search)'
          ],
          exampleTag: 'button',
          exampleBind: { type: 'button' }
        },
        {
          name: 'Icon: Edit',
          classes: 'btn-icon btn-secondary',
          text: '',
          icon: 'bi bi-pencil-square',
          stylesheet: 'assets/style.css (.btn-icon, .btn-icon.btn-secondary)',
          usedIn: [
            'TopicsListView.vue (Edit topic)',
            'AdminBugs.vue (Edit bug)',
            'AdminFeedback.vue (Edit feedback)'
          ],
          exampleTag: 'button',
          exampleBind: { type: 'button', title: 'Edit' }
        },
        {
          name: 'Icon: Send for Review',
          classes: 'btn-icon btn-send-review',
          text: '',
          icon: 'bi bi-send',
          stylesheet: 'assets/style.css (.btn-icon.btn-send-review)',
          usedIn: [
            'TopicsListView.vue actions',
            'AuthorDashboard.vue actions'
          ],
          exampleTag: 'button',
          exampleBind: { type: 'button', title: 'Send for review' }
        },
        {
          name: 'Icon: Sequential Review',
          classes: 'btn-icon btn-seq-review',
          text: '',
          icon: 'bi bi-arrow-right-circle',
          stylesheet: 'assets/style.css (.btn-icon.btn-seq-review)',
          usedIn: [
            'TopicsListView.vue actions',
            'AuthorDashboard.vue actions'
          ],
          exampleTag: 'button',
          exampleBind: { type: 'button', title: 'Sequential review' }
        },
        {
          name: 'Icon: Publish',
          classes: 'btn-icon btn-publish',
          text: '',
          icon: 'bi bi-share',
          stylesheet: 'assets/style.css (.btn-icon.btn-publish)',
          usedIn: [
            'TopicsListView.vue actions',
            'AuthorDashboard.vue actions'
          ],
          exampleTag: 'button',
          exampleBind: { type: 'button', title: 'Publish' }
        },
        {
          name: 'Icon: Archive',
          classes: 'btn-icon btn-archive',
          text: '',
          icon: 'bi bi-archive',
          stylesheet: 'assets/style.css (.btn-icon.btn-archive)',
          usedIn: [
            'AdminBugs.vue actions',
            'AdminFeedback.vue actions'
          ],
          exampleTag: 'button',
          exampleBind: { type: 'button', title: 'Archive' }
        },
        {
          name: 'Link Button',
          classes: 'link-btn',
          text: 'Create your first item',
          icon: '',
          stylesheet: 'assets/style.css (.link-btn)',
          usedIn: [
            'AuthorDashboard.vue (empty states)',
            'PublishDashboard.vue (empty states)',
            'CollectionsDashboard.vue (empty states)'
          ],
          exampleTag: 'button',
          exampleBind: { type: 'button' }
        },
        {
          name: 'Create (solid)',
          classes: 'create-btn',
          text: 'Create',
          icon: '',
          stylesheet: 'assets/style.css (.create-btn)',
          usedIn: [
            'CollectionsDashboard.vue (modal)',
            'TasksView.vue (modal)'
          ],
          exampleTag: 'button',
          exampleBind: { type: 'button' }
        },
        {
          name: 'Toggle',
          classes: 'toggle-btn',
          text: 'Toggle',
          icon: 'bi bi-toggle-on',
          stylesheet: 'assets/style.css (.toggle-btn)',
          usedIn: [
            'ReviewPortal.vue (Compare toggles)'
          ],
          exampleTag: 'button',
          exampleBind: { type: 'button' }
        },
        {
          name: 'Section',
          classes: 'section-btn',
          text: 'Go to Section',
          icon: 'bi bi-arrow-right',
          stylesheet: 'assets/style.css (.section-btn)',
          usedIn: [
            'AdminDashboard.vue (links)',
            'ImportDashboard.vue (links)'
          ],
          exampleTag: 'a',
          exampleBind: { href: '#' }
        },
        {
          name: 'Card Action',
          classes: 'card-action-btn',
          text: 'View',
          icon: 'bi bi-zoom-in',
          stylesheet: 'assets/style.css (.card-action-btn)',
          usedIn: [
            'ImportDashboard.vue (cards)',
            'ReviewsDashboard.vue (cards)'
          ],
          exampleTag: 'button',
          exampleBind: { type: 'button' }
        },
        {
          name: 'Segmented Control',
          classes: 'segmented-control + segmented-btn',
          text: '',
          icon: '',
          stylesheet: 'assets/style.css (.segmented-control, .segmented-btn)',
          usedIn: [
            'TopicEditor.vue (Visual/Markdown mode toggle)',
            'Modal tab toggles'
          ],
          exampleTag: 'div',
          exampleBind: {},
          exampleRender: 'Segmented'
        },
        {
          name: 'Button Group (equal width)',
          classes: 'button-group equal-width',
          text: '',
          icon: '',
          stylesheet: 'assets/style.css (.button-group.equal-width .btn)',
          usedIn: [
            'Form action bars and modal action groups'
          ],
          exampleTag: 'div',
          exampleBind: {},
          exampleRender: 'ButtonGroupEqual'
        },
        {
          name: 'Remove (x small)',
          classes: 'remove-btn',
          text: '×',
          icon: '',
          stylesheet: 'assets/style.css (.remove-btn)',
          usedIn: [
            'ReviewPortal.vue (remove item)'
          ],
          exampleTag: 'button',
          exampleBind: { type: 'button', title: 'Remove' }
        },
        {
          name: 'Login (full-width)',
          classes: 'login-btn',
          text: 'Sign in',
          icon: 'bi bi-box-arrow-in-right',
          stylesheet: 'assets/style.css (.login-btn)',
          usedIn: [
            'LoginView.vue',
            'HeaderBar.vue'
          ],
          exampleTag: 'button',
          exampleBind: { type: 'button' }
  },
        {
          name: 'Cancel (neutral)',
          classes: 'cancel-btn',
          text: 'Cancel',
          icon: '',
          stylesheet: 'assets/style.css (.cancel-btn)',
          usedIn: [
            'CollectionsDashboard.vue (modal)',
            'TasksView.vue (modal)',
            'TopicEditor.vue (dialogs)'
          ],
          exampleTag: 'button',
          exampleBind: { type: 'button' }
        },
        {
          name: 'Export',
          classes: 'export-btn',
          text: 'Download PDF',
          icon: 'bi bi-download',
          stylesheet: 'assets/style.css (.export-btn)',
          usedIn: [
            'PublishPDFView.vue'
          ],
          exampleTag: 'button',
          exampleBind: { type: 'button' }
        },
        {
          name: 'Send',
          classes: 'submit-btn',
          text: 'Send Review',
          icon: 'bi bi-check-lg',
          stylesheet: 'assets/style.css (.submit-btn)',
          usedIn: [
            'ReviewPortal.vue (form submission)',
            'NotificationManagement.vue (save changes)'
          ],
          exampleTag: 'button',
          exampleBind: { type: 'submit' }
        },
        {
          name: 'Quick Action: Create',
          classes: 'quick-action-card',
          text: 'Create Item',
          icon: '',
          stylesheet: 'assets/style.css (.quick-action-card .action-icon)',
          usedIn: [
            'CollectionsDashboard.vue (Create New Collection)',
            'AuthorDashboard.vue (Create New Topic)',
            'AllTasksView.vue / TasksView.vue / AllLinksView.vue (Create actions)'
          ],
          exampleTag: 'div',
          exampleBind: { },
          exampleRender: 'IconPlus'
        },
        {
          name: 'Create First',
          classes: 'create-first-btn',
          text: 'Create Your First Task',
          icon: 'bi bi-plus-lg',
          stylesheet: 'assets/style.css (.create-first-btn)',
          usedIn: [
            'TasksView.vue (empty state)',
            'ProjectsView.vue (empty state)',
            'CollectionsDashboard.vue (empty states)'
          ],
          exampleTag: 'button',
          exampleBind: { type: 'button' }
        },
        {
          name: 'Native / page-scoped',
          classes: 'Unclassed Vue button (native or page-scoped styles)',
          text: 'Native action',
          icon: '',
          stylesheet: 'Owning Vue SFC',
          usedIn: [
            'ArchiveToggleButton.vue, CollectionTopicPane.vue, TagEditor.vue',
            'AllImagesView.vue, BulkReviewPortal.vue, PublicationView.vue',
            'ReviewPortal.vue, SnippetsLibrary.vue, TopicsListView.vue',
            'admin/AdminBugs.vue, admin/AdminFeedback.vue'
          ],
          coversUnclassed: true,
          exampleTag: 'button',
          exampleClasses: 'btn btn-secondary',
          exampleBind: { type: 'button' }
        },
        {
          name: 'Bootstrap outline variants',
          classes: 'btn-outline-danger btn-outline-primary btn-outline-secondary',
          text: 'Outline action',
          icon: 'bi bi-box-arrow-up-right',
          stylesheet: 'Bootstrap plus assets/style.css where overridden',
          usedIn: [
            'ReviewDiffEditor.vue, SequentialReviewModal.vue, SessionTimeoutModal.vue',
            'LimitsModal.vue, IncorporateFeedback.vue, AuditLogView.vue'
          ],
          exampleTag: 'button',
          exampleClasses: 'btn btn-outline-secondary',
          exampleBind: { type: 'button' }
        },
        {
          name: 'Tertiary and compact controls',
          classes: 'btn-tertiary btn-xs btn-compact w-full w-100 px-4 py-2 font-medium text-white bg-indigo-600 rounded-md hover:bg-indigo-700 focus:outline-none focus:ring-2 focus:ring-offset-2 focus:ring-indigo-500',
          text: 'Tertiary',
          icon: '',
          stylesheet: 'VariableSelectionModal.vue and owning page styles',
          usedIn: [
            'VariableSelectionModal.vue',
            'PublishMobileKB.vue and Login.vue'
          ],
          exampleTag: 'button',
          exampleClasses: 'btn btn-secondary btn-sm',
          exampleBind: { type: 'button' }
        },
        {
          name: 'Close and dismissal controls',
          classes: 'plain-close close-btn btn-close message-close-btn close-error toast-close chip-remove',
          text: '×',
          icon: '',
          stylesheet: 'assets/style.css, modal.css, and owning Vue SFCs',
          usedIn: [
            'Application modals and dialogs',
            'UserManagement.vue, Toast.vue, TagEditor.vue, admin pages'
          ],
          exampleTag: 'button',
          exampleClasses: 'plain-close close-btn',
          exampleBind: { type: 'button', title: 'Close' }
        },
        {
          name: 'Editor and rich-text controls',
          classes: 'toolbar-btn dropdown-btn dropdown-item toolbar-icon md-btn rte-image-resize-handle',
          text: 'Editor tool',
          icon: 'bi bi-type-bold',
          stylesheet: 'RichTextEditor.vue, CompactToolbar.vue, SnippetsLibrary.vue',
          usedIn: [
            'RichTextEditor.vue, CompactToolbar.vue, HeaderBar.vue',
            'SnippetsLibrary.vue'
          ],
          exampleTag: 'button',
          exampleClasses: 'btn btn-secondary',
          exampleBind: { type: 'button' }
        },
        {
          name: 'Navigation and utility controls',
          classes: 'nav-btn page-link tab-btn expand-btn hamburger-btn mobile-only scroll-btn up down help-icon-btn icon-btn topic-btn left right back-btn password-toggle usage-badge no-print',
          text: 'Navigate',
          icon: 'bi bi-chevron-right',
          stylesheet: 'Owning Vue SFCs',
          usedIn: [
            'CalendarWidget.vue, AuditLogView.vue, Reviews.vue, ReviewsListView.vue',
            'HeaderBar.vue, NotificationTicker.vue, HelpIcon.vue',
            'PublicationNodeView.vue, OrganizeTopicNode.vue, Login pages',
            'ProjectTimelineView.vue, UsageBadge.vue'
          ],
          exampleTag: 'button',
          exampleClasses: 'btn btn-secondary',
          exampleBind: { type: 'button' }
        },
        {
          name: 'Admin and feedback actions',
          classes: 'asset-select-btn initial-value-remove feedback-btn bug-btn toggle-btn link-btn small secondary primary-btn secondary-btn btn-approve btn-reject btn-delete edit-inline-btn reset-branding-btn asset-delete-btn add-feedback-btn add-reviewer-btn start-seq-btn remove-reviewer-btn me-2 me-3 ms-2',
          text: 'Action',
          icon: 'bi bi-lightning-charge',
          stylesheet: 'Owning admin, feedback, review, and task Vue SFCs',
          usedIn: [
            'AdminSettings.vue, AdminVariablesView.vue, FeedbackWidget.vue',
            'AdminHelpLinks.vue, AdminFindReplace.vue, Reviews.vue',
            'AllTasksView.vue, ReviewPortal.vue, SequentialReviewModal.vue'
          ],
          exampleTag: 'button',
          exampleClasses: 'btn btn-primary',
          exampleBind: { type: 'button' }
        },
        {
          name: 'Import, organization, and publication controls',
          classes: 'clear-btn import-btn form-button collection-bulk-btn move-btn outline-toggle export-btn refresh-btn print-btn btn-export btn-preview btn-refresh mobile-kb-btn view-all-link publish-btn configure-vars publish-html publish-pdf publish-btn-disabled',
          text: 'Page action',
          icon: 'bi bi-lightning-charge',
          stylesheet: 'Owning import, organize, collection, and publication Vue SFCs',
          usedIn: [
            'ImportView.vue, ImportReviewView.vue, Organize.vue, Collections.vue',
            'PublishPDFView.vue, PublishMobileKB.vue, PublicationView.vue',
            'CollectionTree.vue'
          ],
          exampleTag: 'button',
          exampleClasses: 'btn btn-primary',
          exampleBind: { type: 'button' }
        },
        {
          name: 'Tag and media selection controls',
          classes: 'remove-tag-btn btn-overlay',
          text: 'Manage selection',
          icon: 'bi bi-x-circle',
          stylesheet: 'AllTasksView.vue and AllImagesView.vue',
          usedIn: [
            'AllTasksView.vue (remove tag)',
            'AllImagesView.vue (image overlay action)'
          ],
          exampleTag: 'button',
          exampleClasses: 'btn btn-secondary',
          exampleBind: { type: 'button' }
        }
      ]
    }
  },
  methods: {
    isRecentlyStandardized(row) {
      return this.recentlyStandardizedNames.includes(row.name)
    }
  },
  computed: {
    filteredRows() {
      const q = (this.filter || '').toLowerCase()
      if (!q) return this.rows
      return this.rows.filter(r =>
        r.name.toLowerCase().includes(q) ||
        r.classes.toLowerCase().includes(q) ||
        r.usedIn.some(u => u.toLowerCase().includes(q)) ||
        (q.includes('recent') && this.isRecentlyStandardized(r))
      )
    }
  }
}
</script>

<style scoped>
.table-wrapper {
  overflow-x: auto;
}
.catalog-controls {
  display: flex;
  justify-content: flex-end;
  margin-bottom: 1rem;
}
.catalog-table {
  width: 100%;
  border-collapse: collapse;
}
.catalog-table th,
.catalog-table td {
  border: 1px solid var(--border-light-gray);
  padding: 0.75rem;
  vertical-align: middle;
}
.catalog-table thead th {
  background: var(--bg-light-mist-gray);
  text-align: left;
}
.catalog-table code {
  background: var(--bg-light-mist-gray);
  border: 1px solid var(--border-light-gray);
  border-radius: 4px;
  padding: 2px 6px;
  font-size: 0.8rem;
}

.iconplus-preview-icon {
  width: 60px;
  height: 60px;
  display: flex;
  align-items: center;
  justify-content: center;
  border-radius: 8px;
  background: var(--bg-light-mist-gray);
  color: var(--primary-deep-teal);
  margin-right: 1rem;
}

.iconplus-preview-content h3 {
  margin: 0;
  color: var(--text-dark-gray);
  font-weight: 600;
}

.iconplus-preview-content p {
  margin: 0;
  color: var(--text-medium-gray);
  font-size: 0.9rem;
}

.segmented-preview {
  margin: 0;
}

.group-preview {
  min-width: 220px;
}

.recent-badge {
  display: inline-flex;
  align-items: center;
  padding: 0.2rem 0.55rem;
  border-radius: 999px;
  font-size: 0.75rem;
  font-weight: 600;
  background: var(--info-light-blue);
  color: var(--info-dark-blue);
  white-space: nowrap;
}

.recent-badge--muted {
  background: var(--bg-light-mist-gray);
  color: var(--text-medium-gray);
}
</style>
