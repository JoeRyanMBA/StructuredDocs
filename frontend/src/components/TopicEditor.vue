
<template>
  <div class="topic-editor">
    <template v-if="readOnly">
      <h2 class="page-heading">{{ title }}</h2>
      <hr />
      <div
        v-html="abbreviatedHtml"
        class="topic-preview-content"
        @error.capture="handlePreviewImageError"
        @load.capture="handlePreviewImageLoad"
      ></div>
    </template>
    <template v-else>
      <!-- Topic Editor UI -->
      <div class="editor-container">
        <div class="editor-header">
          <h2 class="page-heading">
            {{ pageTitle }}
            <span v-if="topicId" class="object-id-badge" title="Topic ID">#{{ topicId }}</span>
          </h2>
          
          <!-- Save Status -->
          <div v-if="saveSuccess" class="save-status success">
            ✅ {{ saveSuccess }}
          </div>
          
          <!-- Title Field -->
          <div class="form-group">
            <label for="title">Title</label>
            <input 
              id="title"
              v-model="title" 
              type="text" 
              class="form-input title-input"
              placeholder="Enter topic title..."
              required
            />
            <div class="variable-insert" v-if="variableSlugs.length">
              <label class="var-insert-label">Variables</label>
              <input v-model="variableSearch" class="var-search" placeholder="Search…" @input="filterVariables" />
              <select v-model="selectedVariableSlug" @change="handleInsertVariable" class="var-insert-select" :title="selectedVariableSlug ? tokenPreview(selectedVariableSlug) : 'Select variable to insert'">
                <option value="">-- choose --</option>
                <optgroup v-if="recentVariables.length" label="Recent">
                  <option v-for="slug in recentVariables" :key="'r-'+slug" :value="slug">{{ slug }}</option>
                </optgroup>
                <optgroup label="All">
                  <option v-for="slug in filteredVariables" :key="slug" :value="slug">{{ slug }}</option>
                </optgroup>
              </select>
              <button type="button" class="btn btn-sm btn-secondary" @click="openVariablesAdmin" title="Manage variables in new tab">
                Manage
              </button>
            </div>
          </div>
        </div>

        <!-- Tags -->
        <div v-if="topicId" class="form-group tags-group">
          <label>Tags</label>
          <TagEditor ref="topicTagEditor" entity-type="topic" :entity-id="Number(topicId)" />
        </div>

        <div class="editor-controls-row">
          <!-- Editor Mode Toggle -->
          <div class="editor-mode-toggle" role="tablist" aria-label="Select editor mode">
            <button
              type="button"
              role="tab"
              :aria-selected="(editorMode === 'markdown').toString()"
              :tabindex="editorMode === 'markdown' ? 0 : -1"
              :class="['mode-toggle-btn','btn','btn-sm', editorMode === 'markdown' ? 'btn-primary active' : 'btn-secondary']"
              @click="editorMode = 'markdown'"
              title="Edit in raw Markdown"
            >
              📝 <span class="label-text">Markdown</span>
            </button>
            <button
              type="button"
              role="tab"
              :aria-selected="(editorMode === 'wysiwyg').toString()"
              :tabindex="editorMode === 'wysiwyg' ? 0 : -1"
              :class="['mode-toggle-btn','btn','btn-sm', editorMode === 'wysiwyg' ? 'btn-primary active' : 'btn-secondary']"
              @click="editorMode = 'wysiwyg'"
              title="Visual editor"
            >
              📄 <span class="label-text">WYSIWYG</span>
            </button>
            <button
              type="button"
              role="tab"
              :aria-selected="(editorMode === 'preview').toString()"
              :tabindex="editorMode === 'preview' ? 0 : -1"
              :class="['mode-toggle-btn','btn','btn-sm', editorMode === 'preview' ? 'btn-primary active' : 'btn-secondary']"
              @click="editorMode = 'preview'"
              title="Preview rendered content"
            >
              <i class="bi bi-zoom-in" aria-hidden="true"></i> <span class="label-text">Preview</span>
            </button>
          </div>

          <div class="paste-options">
            <label class="paste-option-label">
              <input
                type="checkbox"
                v-model="normalizePastedLineBreaks"
                @change="persistPastePreferences"
              />
              Normalize pasted Word line breaks
            </label>
          </div>
        </div>

        <!-- Content Editor -->
        <div class="editor-content">
          <!-- Markdown Mode -->
          <div v-if="editorMode === 'markdown'" class="markdown-editor">
            <div class="toolbar">
              <button @click="insertMarkdown('**', '**')" class="toolbar-btn">𝐁 Bold</button>
              <button @click="insertMarkdown('*', '*')" class="toolbar-btn">𝐼 Italic</button>
              <button @click="insertMarkdown('`', '`')" class="toolbar-btn">⟨⟩ Code</button>
              <button @click="insertMarkdown('## ', '')" class="toolbar-btn">𝐇𝟐 Header</button>
              <button @click="insertMarkdown('### ', '')" class="toolbar-btn">𝐇𝟑 Header</button>
              <button @click="clearMarkdownFormatting()" class="toolbar-btn" title="Clear formatting from selected text">Tx Clear</button>
              <div class="dropdown toolbar-dropdown">
                <button type="button" class="toolbar-btn dropdown-btn" aria-haspopup="true">
                  • List <span class="toolbar-dropdown__caret">▾</span>
                </button>
                <div class="dropdown-content">
                  <button type="button" class="dropdown-item" @click="insertListMarkdown('bullet', 1)">Level 1</button>
                  <button type="button" class="dropdown-item" @click="insertListMarkdown('bullet', 2)">Level 2</button>
                  <button type="button" class="dropdown-item" @click="insertListMarkdown('bullet', 3)">Level 3</button>
                  <button type="button" class="dropdown-item" @click="insertListMarkdown('bullet', 4)">Level 4</button>
                </div>
              </div>
              <div class="dropdown toolbar-dropdown">
                <button type="button" class="toolbar-btn dropdown-btn" aria-haspopup="true">
                  1. List <span class="toolbar-dropdown__caret">▾</span>
                </button>
                <div class="dropdown-content">
                  <button type="button" class="dropdown-item" @click="insertListMarkdown('ordered', 1)">Level 1</button>
                  <button type="button" class="dropdown-item" @click="insertListMarkdown('ordered', 2)">Level 2</button>
                  <button type="button" class="dropdown-item" @click="insertListMarkdown('ordered', 3)">Level 3</button>
                  <button type="button" class="dropdown-item" @click="insertListMarkdown('ordered', 4)">Level 4</button>
                  <div class="dropdown-divider"></div>
                  <button type="button" class="dropdown-item" @click="insertListMarkdown('ordered', 1, 'continue')">Continue previous numbering</button>
                  <button type="button" class="dropdown-item" @click="insertListMarkdown('ordered', 1, 'restart')">Restart numbering at 1</button>
                </div>
              </div>
              <div class="dropdown toolbar-dropdown">
                <button type="button" class="toolbar-btn dropdown-btn" aria-haspopup="true">
                  ▦ Table <span class="toolbar-dropdown__caret">▾</span>
                </button>
                <div class="dropdown-content">
                  <button type="button" class="dropdown-item" @click="insertMarkdownTable(2, 2)">Insert 2 x 2</button>
                  <button type="button" class="dropdown-item" @click="insertMarkdownTable(3, 3)">Insert 3 x 3</button>
                  <button type="button" class="dropdown-item" @click="insertMarkdownTable(4, 4)">Insert 4 x 4</button>
                  <button type="button" class="dropdown-item" @click="insertMarkdownTableFromPrompt()">Custom size...</button>
                </div>
              </div>
              <button @click="openLinkModal" class="toolbar-btn">🔗 Link</button>
              <button @click="openImageModal" class="toolbar-btn">🖼️ Image</button>
              <button @click="openSnippetSelector" class="toolbar-btn">📑 Insert Snippet</button>
              <button @click="openCreateSnippet" class="toolbar-btn">✂️ Create Snippet</button>
              <button @click="openCreateVariable" class="toolbar-btn" title="Create a publish-time variable from selected text">{} Create Variable</button>
              <button
                type="button"
                @click.prevent.stop="toggleSpellcheck"
                :class="['toolbar-btn', spellcheckEnabled ? 'toolbar-btn--active is-active' : '']"
                :title="spellcheckEnabled ? 'Disable spell check' : 'Enable spell check'"
                :aria-pressed="spellcheckEnabled ? 'true' : 'false'"
              >🔤 Spell Check</button>
            </div>
            <textarea 
              ref="markdownEditor"
              v-model="content" 
              @paste="handleMarkdownPaste"
              @keydown="handleMarkdownEditorKeydown"
              :spellcheck="spellcheckEnabled"
              lang="en-US"
              class="markdown-textarea"
              placeholder="Write your content in Markdown..."
              rows="20"
            ></textarea>
          </div>

          <!-- WYSIWYG Mode -->
          <RichTextEditor
            v-if="editorMode === 'wysiwyg'"
            ref="richEditor"
            :spellcheck="spellcheckEnabled"
            spellcheck-lang="en-US"
            @update:model-value="onRichEditorUpdate"
            @paste="handleWysiwygPaste"
            @drop="handleWysiwygDrop"
          >
            <template #toolbar-extra>
              <button @click="openLinkModal" class="toolbar-btn" title="Insert link" aria-label="Insert link">🔗</button>
              <button @click="openSnippetSelector" class="toolbar-btn" title="Insert snippet" aria-label="Insert snippet">📑</button>
              <button @click="openCreateSnippet" class="toolbar-btn" title="Create snippet from selection" aria-label="Create snippet">✂️</button>
              <button @click="openCreateVariable" class="toolbar-btn" title="Create variable from selection" aria-label="Create variable from selection">{}</button>
              <button
                type="button"
                @click.prevent.stop="toggleSpellcheck"
                :class="['toolbar-btn', spellcheckEnabled ? 'toolbar-btn--active is-active' : '']"
                :title="spellcheckEnabled ? 'Disable spell check' : 'Enable spell check'"
                :aria-label="spellcheckEnabled ? 'Disable spell check' : 'Enable spell check'"
                :aria-pressed="spellcheckEnabled ? 'true' : 'false'"
              >🔤</button>
            </template>
            <template #toolbar-image-extra>
              <button @click="openImageModal" class="toolbar-btn" title="Insert image" aria-label="Insert image">🖼️</button>
            </template>
          </RichTextEditor>

          <!-- Preview Mode -->
          <div v-if="editorMode === 'preview'" class="preview-mode">
            <div v-if="allTags.length > 0" class="preview-audience-bar">
              <span class="preview-audience-label">🎯 Audience:</span>
              <label v-for="tag in allTags" :key="tag.id" class="preview-tag-check">
                <input type="checkbox" :value="tag.id" v-model="selectedTagIds" />
                {{ tag.name }}
              </label>
              <span class="preview-audience-hint">Select tags to preview audience-specific content</span>
            </div>
            <div
              class="preview-content"
              v-html="previewHtml"
              @error.capture="handlePreviewImageError"
              @load.capture="handlePreviewImageLoad"
            ></div>
          </div>
        </div>

        <!-- Active Snippets Bar -->
        <div v-if="activeSnippets.length > 0" class="active-snippets-bar">
          <div class="active-snippets-label">📑 Snippets in this topic:</div>
          <div class="active-snippets-list">
            <div v-for="s in activeSnippets" :key="s.id" class="active-snippet-item">
              <span class="active-snippet-title">{{ s.title }}</span>
              <button @click="openEditSnippet(s.id)" class="snip-action-btn snip-edit-btn" title="Edit snippet">✏️ Edit</button>
              <button @click="removeSnippetFromContent(s.id)" class="snip-action-btn snip-remove-btn" title="Remove from topic">✕ Remove</button>
            </div>
          </div>
          <span v-if="editSnippetError && !showEditSnippetModal" class="text-danger ms-2 small">{{ editSnippetError }}</span>
        </div>

        <!-- Actions -->
        <div v-if="!embedded" class="editor-actions">
          <button
            type="button"
            @click="saveTopic"
            :disabled="isSaving || !title.trim()"
            class="btn btn-primary"
          >
            {{ isSaving ? 'Saving...' : (topicId ? 'Update Topic' : 'Create Topic') }}
          </button>

          <button
            v-if="topicId && !embedded"
            type="button"
            @click="$emit('show-review-modal')"
            class="btn btn-secondary"
          >
            Send for Review
          </button>

          <button
            v-if="topicId && !embedded"
            type="button"
            @click="$emit('show-sequential-modal')"
            class="btn btn-secondary"
          >
            Sequential Review
          </button>

          <button
            type="button"
            @click="embedded ? $emit('close') : $router.go(-1)"
            class="btn btn-secondary"
          >
            Close
          </button>
        </div>

        <section v-if="!topicId" class="markdown-cheat-sheet" aria-label="Markdown cheat sheet">
          <h3 class="markdown-cheat-sheet__title">Markdown cheat sheet</h3>
          <p class="markdown-cheat-sheet__intro">Most-used formatting for topic content.</p>
          <div class="markdown-cheat-sheet__grid">
            <div class="markdown-cheat-sheet__item">
              <span class="markdown-cheat-sheet__label">Heading</span>
              <code>## Section heading</code>
            </div>
            <div class="markdown-cheat-sheet__item">
              <span class="markdown-cheat-sheet__label">Bold</span>
              <code>**Bold text**</code>
            </div>
            <div class="markdown-cheat-sheet__item">
              <span class="markdown-cheat-sheet__label">Italic</span>
              <code>*Italic text*</code>
            </div>
            <div class="markdown-cheat-sheet__item">
              <span class="markdown-cheat-sheet__label">Link</span>
              <code>[Link text](https://example.com)</code>
            </div>
            <div class="markdown-cheat-sheet__item">
              <span class="markdown-cheat-sheet__label">Bullet list</span>
              <code class="markdown-cheat-sheet__example">- Level 1
    - Level 2
        - Level 3
            - Level 4</code>
            </div>
            <div class="markdown-cheat-sheet__item">
              <span class="markdown-cheat-sheet__label">Numbered list</span>
              <code class="markdown-cheat-sheet__example">1. Level 1
    1. Level 2
        1. Level 3
            1. Level 4</code>
            </div>
            <div class="markdown-cheat-sheet__item">
              <span class="markdown-cheat-sheet__label">Quote</span>
              <code>&gt; Highlighted note</code>
            </div>
            <div class="markdown-cheat-sheet__item">
              <span class="markdown-cheat-sheet__label">Inline code</span>
              <code>`code snippet`</code>
            </div>
          </div>
        </section>
      </div>

      <!-- Link Modal -->
  <div v-if="showLinkModal" class="modal-overlay" @click.self="showLinkModal = false">
        <div class="modal-content" @click.stop>
          <div class="modal-header-row modal-header">
            <h3>Insert Link</h3>
            <button @click="showLinkModal = false" class="plain-close close-btn">&times;</button>
          </div>
          <div class="modal-body">
            <div class="tabs">
              <div class="segmented-control" role="tablist" aria-label="Insert link mode">
                <button
                  type="button"
                  role="tab"
                  :aria-selected="(linkInsertMode === 'manual').toString()"
                  :tabindex="linkInsertMode === 'manual' ? 0 : -1"
                  :class="['segmented-btn','btn','btn-sm', linkInsertMode === 'manual' ? 'btn-primary active' : 'btn-secondary']"
                  @click="linkInsertMode = 'manual'"
                  title="Enter link text and URL manually"
                >Manual</button>
                <button
                  type="button"
                  role="tab"
                  :aria-selected="(linkInsertMode === 'existing').toString()"
                  :tabindex="linkInsertMode === 'existing' ? 0 : -1"
                  :class="['segmented-btn','btn','btn-sm', linkInsertMode === 'existing' ? 'btn-primary active' : 'btn-secondary']"
                  @click="openExistingLinks"
                  title="Choose from existing saved links"
                >Existing</button>
                <button
                  type="button"
                  role="tab"
                  :aria-selected="(linkInsertMode === 'upload').toString()"
                  :tabindex="linkInsertMode === 'upload' ? 0 : -1"
                  :class="['segmented-btn','btn','btn-sm', linkInsertMode === 'upload' ? 'btn-primary active' : 'btn-secondary']"
                  @click="linkInsertMode = 'upload'"
                  title="Upload an image and link to it"
                >Upload Image</button>
                <button
                  type="button"
                  role="tab"
                  :aria-selected="(linkInsertMode === 'topic').toString()"
                  :tabindex="linkInsertMode === 'topic' ? 0 : -1"
                  :class="['segmented-btn','btn','btn-sm', linkInsertMode === 'topic' ? 'btn-primary active' : 'btn-secondary']"
                  @click="openTopicLinks"
                  title="Link to another topic in this application"
                >Topic</button>
              </div>
            </div>
            <div v-if="linkInsertMode === 'manual'">
            <div class="form-group">
              <label>Link Text</label>
              <input v-model="linkText" type="text" class="form-input" placeholder="Display text">
            </div>
            <div class="form-group">
              <label>URL</label>
              <input v-model="linkUrl" type="url" class="form-input" placeholder="https://example.com">
            </div>
            </div>
            <div v-else-if="linkInsertMode === 'existing'">
              <div class="form-group">
                <label>Search Links</label>
                <input v-model="linkSearch" type="text" class="form-input" placeholder="Search by title, description, reference, or URL" @input="debouncedFetchLinks">
              </div>
              <div class="resource-list" v-if="availableLinks && availableLinks.length">
                <div 
                  v-for="link in availableLinks" 
                  :key="link.id" 
                  class="resource-item"
                  :class="{ selected: selectedExistingLink && selectedExistingLink.id === link.id }"
                  @click="selectExistingLink(link)"
                >
                  <div class="resource-title">{{ link.title }} <span v-if="link.reference_code" class="muted">({{ link.reference_code }})</span></div>
                  <div class="resource-sub">{{ link.url }}</div>
                </div>
              </div>
              <div class="empty-state" v-else>No links found.</div>
            </div>
            <div v-else-if="linkInsertMode === 'upload'">
              <div class="form-group">
                <label>Upload Image (becomes link URL)</label>
                <input type="file" accept="image/*" @change="onLinkUploadSelect" />
              </div>
              <div class="upload-status" v-if="linkUploadMessage">{{ linkUploadMessage }}</div>
              <div class="upload-actions">
                <button class="btn btn-primary" :disabled="linkUploadUploading || !linkUploadFile" @click="uploadLinkImage">
                  {{ linkUploadUploading ? 'Uploading...' : 'Upload & Use as Link' }}
                </button>
              </div>
              <div class="form-group" v-if="linkUrl">
                <label>Resulting URL</label>
                <input v-model="linkUrl" type="url" class="form-input">
              </div>
              <div class="form-group" v-if="linkText === '' && linkUrl">
                <label>Link Text</label>
                <input v-model="linkText" type="text" class="form-input" placeholder="Display text">
              </div>
            </div>
            <div v-else-if="linkInsertMode === 'topic'">
              <div class="form-group">
                <label>Search Topics</label>
                <input v-model="topicSearch" type="text" class="form-input" placeholder="Search by title" @input="debouncedFetchTopics" autofocus>
              </div>
              <div class="resource-list" v-if="availableTopics && availableTopics.length">
                <div
                  v-for="topic in availableTopics"
                  :key="topic.id"
                  class="resource-item"
                  :class="{ selected: selectedTopicLink && selectedTopicLink.id === topic.id }"
                  @click="selectTopicLink(topic)"
                >
                  <div class="resource-title">{{ topic.title }}</div>
                  <div class="resource-sub muted">{{ topic.status }}</div>
                </div>
              </div>
              <div class="empty-state" v-else-if="topicSearch">No topics found.</div>
              <div class="empty-state muted" v-else>Start typing to search topics.</div>
              <div v-if="topicLinkWarning" class="link-warning">
                <span>⚠️ This topic is not in any shared collection and may not be published together.</span>
              </div>
            </div>
          </div>
          <div class="modal-footer">
            <button @click="insertLink" class="btn btn-primary">Insert Link</button>
            <button @click="showLinkModal = false" class="btn btn-secondary">Cancel</button>
          </div>
        </div>
      </div>

      <!-- Image Modal -->
  <div v-if="showImageModal" class="modal-overlay" @click.self="showImageModal = false">
        <div class="modal-content" @click.stop>
          <div class="modal-header-row modal-header">
            <h3>Insert Image</h3>
            <button @click="showImageModal = false" class="plain-close close-btn">&times;</button>
          </div>
          <div class="modal-body">
            <div class="tabs">
              <div class="segmented-control" role="tablist" aria-label="Insert image mode">
                <button
                  type="button"
                  role="tab"
                  :aria-selected="(imageInsertMode === 'url').toString()"
                  :tabindex="imageInsertMode === 'url' ? 0 : -1"
                  :class="['segmented-btn','btn','btn-sm', imageInsertMode === 'url' ? 'btn-primary active' : 'btn-secondary']"
                  @click="imageInsertMode = 'url'"
                  title="Provide a direct image URL"
                >By URL</button>
                <button
                  type="button"
                  role="tab"
                  :aria-selected="(imageInsertMode === 'existing').toString()"
                  :tabindex="imageInsertMode === 'existing' ? 0 : -1"
                  :class="['segmented-btn','btn','btn-sm', imageInsertMode === 'existing' ? 'btn-primary active' : 'btn-secondary']"
                  @click="openExistingImages"
                  title="Browse previously uploaded images"
                >Browse</button>
                <button
                  type="button"
                  role="tab"
                  :aria-selected="(imageInsertMode === 'upload').toString()"
                  :tabindex="imageInsertMode === 'upload' ? 0 : -1"
                  :class="['segmented-btn','btn','btn-sm', imageInsertMode === 'upload' ? 'btn-primary active' : 'btn-secondary']"
                  @click="imageInsertMode = 'upload'"
                  title="Upload an image from your computer"
                >Upload</button>
              </div>
            </div>
            <div v-if="imageInsertMode === 'url'">
            <div class="form-group">
              <label>Image URL</label>
              <input v-model="imageUrl" type="url" class="form-input" placeholder="https://example.com/image.jpg">
            </div>
            <div class="form-group">
              <label>Alt Text</label>
              <input v-model="imageAlt" type="text" class="form-input" placeholder="Description of image">
            </div>
            </div>
            <div v-else-if="imageInsertMode === 'existing'">
              <div class="form-group">
                <label>Search Images</label>
                <input v-model="imageSearch" type="text" class="form-input" placeholder="Filter by filename" @input="filterImages">
              </div>
              <label class="image-thumbnail-control">
                <span>Thumbnail size</span>
                <input v-model.number="imageThumbnailSize" type="range" min="100" max="240" step="20" aria-label="Thumbnail size">
              </label>
                <div class="image-grid image-picker-grid" :style="{ '--image-thumbnail-size': imageThumbnailSize + 'px' }" v-if="availableImages && availableImages.length">
                  <div 
                    v-for="img in filteredImages" 
                    :key="img.id" 
                    class="image-item" 
                    :class="{ selected: selectedExistingImage && selectedExistingImage.id === img.id }"
                    @click="selectExistingImage(img)"
                  >
                    <img :src="imageDisplayUrl(img)" :alt="img.alt_text || img.filename" @error="handleImageError($event, img)">
                    <div class="image-caption">{{ img.filename }}</div>
                    <div class="image-source-badge">{{ formatImageSource(img.source) }}</div>
                  </div>
                </div>
              <div class="empty-state" v-else>No images found.</div>
            </div>
            <div v-else>
              <div class="form-group">
                <label>Upload Image</label>
                <input type="file" accept="image/*" @change="onImageUploadSelect" />
              </div>
              <div class="upload-status" v-if="imageUploadMessage">{{ imageUploadMessage }}</div>
              <div class="form-group">
                <label>Alt Text</label>
                <input v-model="imageAlt" type="text" class="form-input" placeholder="Description of image">
              </div>
            </div>
            <div class="form-group">
              <label>Caption (optional)</label>
              <input v-model="imageCaption" type="text" class="form-input" placeholder="Image caption shown below the image">
            </div>
          </div>
          <div class="modal-footer">
            <button @click="insertImage" class="btn btn-primary" :disabled="imageUploadUploading">
              {{ imageUploadUploading ? 'Uploading...' : 'Insert Image' }}
            </button>
            <button @click="showImageModal = false" class="btn btn-secondary">Cancel</button>
          </div>
        </div>
      </div>


    </template>

    <!-- Snippet Selector Modal -->
    <SnippetSelector
      v-if="showSnippetSelector"
      @select="insertSnippet"
      @close="showSnippetSelector = false"
    />

    <!-- Create Variable Modal -->
    <div v-if="showCreateVariableModal" class="modal-overlay" @click.self="closeCreateVariableModal">
      <div class="modal-content variable-modal" @click.stop>
        <div class="modal-header">
          <h3>Create Publish-time Variable</h3>
          <button class="close-btn" @click="closeCreateVariableModal">×</button>
        </div>
        <form @submit.prevent="submitCreateVariable">
          <div class="modal-body">
            <p class="modal-help">The selected text will be saved as the variable's default value and replaced with its token.</p>
            <label class="form-label">Name <span class="required">*</span></label>
            <input v-model="createVariableForm.name" type="text" class="form-control mb-3" maxlength="120" @input="handleVariableNameInput" autofocus />
            <label class="form-label">Slug <span class="required">*</span></label>
            <input
              v-model="createVariableForm.slug"
              type="text"
              class="form-control mb-2"
              maxlength="120"
              @input="handleVariableSlugInput"
            />
            <div class="variable-token-preview">Token: <code>{{ variableTokenPreview }}</code></div>
            <label class="form-label mt-3">Default value</label>
            <textarea class="form-control variable-default-value" :value="createVariableValue" rows="3" readonly></textarea>
            <div v-if="createVariableError" class="error-banner mt-3" role="alert">{{ createVariableError }}</div>
          </div>
          <div class="modal-footer">
            <button type="submit" class="btn btn-primary" :disabled="createVariableSaving || !canCreateVariable">
              {{ createVariableSaving ? 'Creating…' : 'Create & Insert' }}
            </button>
            <button type="button" class="btn btn-secondary" @click="closeCreateVariableModal">Cancel</button>
          </div>
        </form>
      </div>
    </div>

    <!-- Create Snippet Modal -->
    <div v-if="showCreateSnippetModal" class="modal-overlay" @click.self="showCreateSnippetModal = false">
      <div class="modal-content snippet-modal">
        <div class="modal-header">
          <h3>✂️ Create Snippet</h3>
          <button class="close-btn" @click="showCreateSnippetModal = false">×</button>
        </div>
        <div class="modal-body">
          <label class="form-label">Title <span class="required">*</span></label>
          <input
            v-model="createSnippetForm.title"
            type="text"
            class="form-control mb-3"
            placeholder="Snippet title…"
            autofocus
          />
          <label class="form-label">Content</label>
          <RichTextEditor v-model="createSnippetForm.content" class="snippet-create-editor" />
        </div>
        <div class="modal-footer">
          <button
            class="btn btn-primary"
            :disabled="!createSnippetForm.title.trim() || createSnippetSaving"
            @click="submitCreateSnippet"
          >{{ createSnippetSaving ? 'Creating…' : 'Create Snippet' }}</button>
          <button class="btn btn-secondary" @click="showCreateSnippetModal = false">Cancel</button>
          <span v-if="createSnippetError" class="text-danger ms-2">{{ createSnippetError }}</span>
        </div>
      </div>
    </div>

    <!-- Edit Snippet Modal -->
    <div v-if="showEditSnippetModal && editSnippetData" class="modal-overlay" @click.self="showEditSnippetModal = false">
      <div class="modal-content snippet-modal">
        <div class="modal-header">
          <h3>✏️ Edit Snippet</h3>
          <button class="close-btn" @click="showEditSnippetModal = false">×</button>
        </div>
        <div class="modal-body">
          <label class="form-label">Title <span class="required">*</span></label>
          <input
            v-model="editSnippetData.title"
            type="text"
            class="form-control mb-3"
            placeholder="Snippet title…"
          />
          <label class="form-label">Content (Markdown)</label>
          <textarea
            v-model="editSnippetData.content"
            class="form-control snippet-content-area"
            placeholder="Snippet content in Markdown…"
            rows="8"
          ></textarea>
        </div>
        <div class="modal-footer">
          <button
            class="btn btn-primary"
            :disabled="!editSnippetData.title.trim() || editSnippetSaving"
            @click="submitEditSnippet"
          >{{ editSnippetSaving ? 'Saving…' : 'Save Snippet' }}</button>
          <button class="btn btn-secondary" @click="showEditSnippetModal = false">Cancel</button>
          <span v-if="editSnippetError" class="text-danger ms-2">{{ editSnippetError }}</span>
        </div>
      </div>
    </div>
  </div>
</template>

<script>
import { marked } from 'marked'
import { getImageUrl as getResolvedImageUrl, getRetryImageSrc } from '@/services/imageUrl'
import { API_BASE, apiGet, apiPost, apiPut } from '@/api/base'
import axiosInstance from '@/api/axiosInstance'
import { toast } from '@/composables/useToast'
import { htmlToMarkdown } from '@/utils/htmlToMarkdown'
import { uploadInlineImageDataUrls } from '@/utils/uploadInlineImageDataUrls'
import { sanitizeHtml } from '@/utils/sanitize'
import { createSnippet, getSnippet, updateSnippet } from '@/api/snippets.js'
import { searchTopics } from '@/api/topics.js'
import { createVariable, getVariables, validateVariableSlug } from '@/api/variables.js'
import { generateVariableSlug, sanitizeVariableSlug, variableToken } from '@/utils/variableTokens.js'
import TagEditor from '@/components/TagEditor.vue'
import SnippetSelector from '@/components/SnippetSelector.vue'
import RichTextEditor from '@/components/RichTextEditor.vue'

export default {
  name: 'TopicEditor',
  components: { TagEditor, SnippetSelector, RichTextEditor },
  props: {
    embedded: {
      type: Boolean,
      default: false
    },
    topicId: {
      type: [String, Number],
      default: null
    },
    initialTitle: {
      type: String,
      default: ''
    },
    initialContent: {
      type: String,
      default: ''
    },
    initialFrontmatter: {
      type: String,
      default: ''
    },
    readOnly: {
      type: Boolean,
      default: false
    }
  },
  data() {
    return {
      title: this.initialTitle,
      content: this.initialContent,
      frontmatter: this.initialFrontmatter,
      isSaving: false,
      saveSuccess: null,
      showMarkdownCheatsheet: false,
      showImageModal: false,
      showLinkModal: false,
      showTableModal: false,
      editorMode: 'wysiwyg',
      spellcheckEnabled: true,
      wysiwygUpdateTimeout: null,
      allTags: [],
      selectedTagIds: [],
      previewHtml: '',
      tableRows: 3,
      tableCols: 3,
  imageInsertMode: 'url',
  imageUploadFile: null,
  imageUploadUploading: false,
  imageUploadMessage: '',
  imageUploadPreview: '',
      imageUrl: '',
      imageAlt: '',
      imageCaption: '',
      availableImages: [],
  filteredImages: [],
  imageSearch: '',
  imageThumbnailSize: 160,
      linkInsertMode: 'manual',
  linkUploadFile: null,
  linkUploadUploading: false,
  linkUploadMessage: '',
      linkText: '',
      linkTitle: '',
      linkUrl: '',
  availableLinks: [],
  linkSearch: '',
  _debounceTimer: null,
  variableSlugs: [],
  filteredVariables: [],
  recentVariables: [],
  variableSearch: '',
  selectedVariableSlug: '',
  normalizePastedLineBreaks: true,
  selectedExistingImage: null,
  selectedExistingLink: null,
  savedWysiwygRange: null,
  // Topic link tab state
  topicSearch: '',
  availableTopics: [],
  selectedTopicLink: null,
  topicLinkWarning: false,
  currentTopicCollectionIds: [],
  showSnippetSelector: false,
  showCreateSnippetModal: false,
  showEditSnippetModal: false,
  createSnippetForm: { title: '', content: '' },
  createSnippetBounds: null,
  createSnippetSaving: false,
  createSnippetError: '',
  showCreateVariableModal: false,
  createVariableForm: { name: '', slug: '' },
  createVariableSlugAuto: true,
  createVariableValue: '',
  createVariableBounds: null,
  createVariableSaving: false,
  createVariableError: '',
  editSnippetData: null,
  editSnippetSaving: false,
  editSnippetError: '',
    }
  },
  computed: {
    variableTokenPreview() {
      return variableToken(this.createVariableForm.slug || generateVariableSlug(this.createVariableForm.name) || 'variable_name')
    },
    canCreateVariable() {
      return Boolean(
        this.createVariableForm.name.trim()
        && /^[a-z][a-z0-9_-]*$/.test(this.createVariableForm.slug)
        && this.createVariableValue
      )
    },
    currentUserData() {
      return JSON.parse(localStorage.getItem('user') || '{}')
    },
    apiBase() {
      return API_BASE || ''
    },
    apiBaseHost() {
      try {
        if (!this.apiBase) return ''

        if (this.apiBase.startsWith('http')) {
          const url = new URL(this.apiBase)
          if (url.pathname.endsWith('/api')) {
            url.pathname = url.pathname.slice(0, -4) || '/'
          }
          const normalizedPath = url.pathname.replace(/\/+$/, '')
          return normalizedPath ? `${url.origin}${normalizedPath}` : url.origin
        }

        return this.apiBase.replace(/\/api\/?$/, '') || ''
      } catch (_e) {
        return ''
      }
    },
    markdownPreview() {
      if (!this.content) return ''
      // Use marked library if available, otherwise return plain text
      if (typeof marked !== 'undefined') {
        return marked(this.content)
      }
      return this.content.replace(/\n/g, '<br>')
    },
    renderedMarkdown() {
      // Strip Pandoc-style image size attributes like {width="4.0in" height="2.0in"}
      // before rendering so they don't appear as literal text next to images.
      const content = (this.content || '').replace(/(\!\[[^\]]*\]\([^)]+\))\{[^}]*\}/g, '$1')

      // Custom renderer to handle broken images
      const renderer = new marked.Renderer()

      const escapeAttr = (value) => String(value ?? '')
        .replace(/&/g, '&amp;')
        .replace(/"/g, '&quot;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')

      // Override image rendering to add error handling
      renderer.image = function(...args) {
        let href = ''
        let title = ''
        let text = ''

        // marked v16 passes a single token object; older versions pass (href, title, text)
        if (args.length === 1 && args[0] && typeof args[0] === 'object') {
          const token = args[0]
          href = token.href || ''
          title = token.title || ''
          text = token.text || ''
        } else {
          href = args[0] || ''
          title = args[1] || ''
          text = args[2] || ''
        }

        const safeHref = escapeAttr(href)
        const safeTitle = escapeAttr(title)
        const safeText = escapeAttr(text)

        let out = '<img src="' + safeHref + '" alt="' + safeText + '"'
        if (title) {
          out += ' title="' + safeTitle + '"'
        }

        out += '>'

        return out
      }

      let rendered = marked.parse(content, {
        breaks: false,
        gfm: true,
        html: true,
        renderer
      })
      
      // Post-process to add helpful messages for problematic image patterns
      if (content.includes('media/')) {
        rendered += '<div class="image-warning" style="background: #fff3cd; border: 1px solid #ffeaa7; padding: 10px; margin: 10px 0; border-radius: 4px;"><strong>⚠️ Image Display Issue:</strong> This topic contains images with "media/" paths that won\'t display in the editor. Use the 🖼️ button to upload images properly.</div>'
      }
      
      if (content.includes('.emf')) {
        rendered += '<div class="image-warning" style="background: #f8d7da; border: 1px solid #f5c6cb; padding: 10px; margin: 10px 0; border-radius: 4px;"><strong>🚫 Unsupported Format:</strong> This topic contains .emf images which are not web-compatible. Please convert to .png and re-upload using the 🖼️ button.</div>'
      }
      
      if (content.match(/\{width=|{height=/)) {
        // Attributes already stripped above; this branch is a no-op safety guard.
      }
      
      // Post-process: in preview mode we use previewHtml (async, tag-aware).
      // Strip any snippet placeholders that may appear if content is used elsewhere.
      if (rendered.includes('sd-snippet-ref')) {
        // Sanitize before parsing into a live DOM node.  Otherwise an image
        // event handler can run while the detached snippet container is built.
        rendered = sanitizeHtml(rendered)
        const tmp = document.createElement('div')
        tmp.innerHTML = rendered
        tmp.querySelectorAll('.sd-snippet-ref').forEach(el => el.remove())
        rendered = tmp.innerHTML
      }

      return sanitizeHtml(rendered)
    },
    pageTitle() {
      return this.topicId ? 'Edit Topic' : 'Create a New Topic'
    },
    activeSnippets() {
      // Extract unique snippets referenced in the current content
      const seen = new Set()
      const result = []
      const titleMap = {}
      for (const m of this.content.matchAll(/data-snippet-id="(\d+)"[\s\S]*?<strong>([^<]+)<\/strong>/g)) {
        if (!titleMap[m[1]]) titleMap[m[1]] = m[2]
      }
      for (const m of this.content.matchAll(/data-snippet-id="(\d+)"/g)) {
        const id = parseInt(m[1])
        if (!seen.has(id)) {
          seen.add(id)
          result.push({ id, title: titleMap[String(id)] || `Snippet #${id}` })
        }
      }
      return result
    },
    abbreviatedHtml() {
      const text = this.content || ''
      const shortText = text.length > 200 ? text.substring(0, 200) : text
      return sanitizeHtml(marked(shortText))
    },
    /* True if any field differs from last saved snapshot */
    isDirty() {
      if (this.readOnly || this.isSaving) return false
      if (!this.lastSaved) return false
      return (
        this.title !== this.lastSaved.title ||
        this.content !== this.lastSaved.content ||
        this.frontmatter !== this.lastSaved.frontmatter
      )
    }
  },
  watch: {
    editorMode(newMode, oldMode) {
      if (oldMode === 'wysiwyg') {
        // Flush the latest WYSIWYG state to this.content before leaving it
        this.updateContentFromWysiwyg()
      }
      if (newMode === 'wysiwyg') {
        this.$nextTick(() => {
          this._initWysiwygContent()
        })
      } else if (newMode === 'preview') {
        this._renderPreview()
      } else if (newMode === 'markdown') {
        this.$nextTick(() => this.resizeMarkdownEditor())
      }
    },
    selectedTagIds() {
      if (this.editorMode === 'preview') {
        this._renderPreview()
      }
    },
    spellcheckEnabled(newValue) {
      if (this.editorMode === 'wysiwyg') {
        this.$nextTick(() => {
          this.$refs.richEditor?.setSpellcheck?.(newValue)
        })
      }
    },
    // Remove content->HTML sync in wysiwyg to avoid caret jumping.
    initialContent(newValue) {
      this.content = newValue
    },
    content() {
      if (this.editorMode === 'markdown') {
        this.$nextTick(() => this.resizeMarkdownEditor())
      }
    },
    initialTitle(newValue) {
      this.title = newValue
    },
    initialFrontmatter(newValue) {
      this.frontmatter = newValue
    }
  },
  mounted() {
    // Establish initial snapshot after mount
    this.setSnapshot()
    // Warn on tab/window close if there are unsaved edits
    window.addEventListener('beforeunload', this.beforeUnloadHandler)
  this.loadVariables()
  this.loadRecentVariables()
  this.loadSpellcheckPreferences()
  this.loadPastePreferences()
  this.loadTags()
    // Initialize WYSIWYG editor content without creating a reactive loop that resets caret
    if(this.editorMode === 'wysiwyg'){
      this.$nextTick(() => {
        this._initWysiwygContent()
      })
    }
  },
  unmounted() {
    window.removeEventListener('beforeunload', this.beforeUnloadHandler)
  },
  beforeRouteLeave(to, from, next) {
    if (this.readOnly || !this.isDirty) return next()
    const answer = window.confirm('You have unsaved changes. Leave this page without saving?')
    if (answer) {
      return next()
    }
    next(false)
  },
  methods: {
    handlePreviewImageError(event) {
      const image = event.target
      if (!(image instanceof HTMLImageElement)) return
      image.style.border = '2px dashed #ff6b6b'
      image.style.padding = '10px'
      if (!image.alt.startsWith('❌ Image not found: ')) {
        image.alt = `❌ Image not found: ${image.alt || image.getAttribute('src') || ''}`
      }
      image.title = 'Click the 🖼️ button to upload this image'
    },
    handlePreviewImageLoad(event) {
      const image = event.target
      if (!(image instanceof HTMLImageElement)) return
      image.style.border = 'none'
      image.style.padding = '0'
    },
    normalizeSoftWrappedPastedText(input) {
      const lines = (input || '').replace(/\r\n?/g, '\n').split('\n')
      const out = []
      let buffer = []

      const flushBuffer = () => {
        if (!buffer.length) return
        const merged = buffer.join(' ').replace(/\s{2,}/g, ' ').trim()
        if (merged) out.push(merged)
        buffer = []
      }

      const isStructuralLine = (line) => {
        const t = line.trim()
        if (!t) return true
        return /^(#{1,6}\s+|[-*+]\s+|\d+\.\s+|>\s*|```|\|.*\||-{3,}$|!\[|\[[^\]]+\]:)/.test(t)
      }

      lines.forEach(line => {
        if (!line.trim()) {
          flushBuffer()
          out.push('')
          return
        }

        if (isStructuralLine(line)) {
          flushBuffer()
          out.push(line.trimEnd())
          return
        }

        buffer.push(line.trim())
      })

      flushBuffer()

      return out.join('\n').replace(/\n{3,}/g, '\n\n').trimEnd()
    },
    handleMarkdownPaste(event) {
      if (!this.normalizePastedLineBreaks) return

      const clipboard = event.clipboardData
      if (!clipboard) return

      const textarea = this.$refs.markdownEditor
      if (!textarea) return

      const pastedText = clipboard.getData('text/plain')
      if (!pastedText) return

      event.preventDefault()

      const normalized = this.normalizeSoftWrappedPastedText(pastedText)
      const start = textarea.selectionStart
      const end = textarea.selectionEnd
      const before = this.content.slice(0, start)
      const after = this.content.slice(end)

      this.content = before + normalized + after

      this.$nextTick(() => {
        textarea.focus()
        const cursor = start + normalized.length
        textarea.setSelectionRange(cursor, cursor)
      })
    },
    handleMarkdownEditorKeydown(event) {
      if (event.key !== 'Tab' || event.shiftKey) return

      const textarea = this.$refs.markdownEditor
      if (!textarea) return

      event.preventDefault()
      textarea.setRangeText('\t', textarea.selectionStart, textarea.selectionEnd, 'end')
      this.content = textarea.value
    },
    resizeMarkdownEditor() {
      const textarea = this.$refs.markdownEditor
      if (!textarea) return
      textarea.style.height = 'auto'
      textarea.style.height = `${Math.max(textarea.scrollHeight, window.innerHeight * 0.58)}px`
    },
    openLinkModal() {
      if (this.editorMode === 'wysiwyg') {
        this.captureWysiwygSelection()
      }
      this.showLinkModal = true
    },
    openImageModal() {
      if (this.editorMode === 'wysiwyg') {
        this.captureWysiwygSelection()
      }
      this.resetImageUploadState()
      this.showImageModal = true
    },
    resetImageUploadState() {
      this.imageUploadFile = null
      this.imageUploadMessage = ''
      this.imageUploadPreview = ''
    },
    captureWysiwygSelection() {
      this.$refs.richEditor?.saveSelection()
    },
    restoreWysiwygSelection() {
      return this.$refs.richEditor?.restoreSelection() || false
    },
    async loadTags() {
      try {
        const data = await apiGet('/api/tags/')
        this.allTags = Array.isArray(data) ? data : (data.tags || [])
      } catch (error) {
        console.warn('Failed to load tags for preview', error)
      }
    },
    async loadVariables() {
      try {
        const variables = await getVariables()
        if (Array.isArray(variables)) {
          this.variableSlugs = variables.map(variable => variable.slug).sort()
          this.filteredVariables = this.variableSlugs.slice()
        }
      } catch (_error) {
        // Variable loading is optional; keep the editor usable if the request fails.
      }
    },
    filterVariables() {
      const query = this.variableSearch.trim().toLowerCase()
      if (!query) {
        this.filteredVariables = this.variableSlugs.slice()
        return
      }
      this.filteredVariables = this.variableSlugs.filter(slug => slug.toLowerCase().includes(query))
    },
    tokenPreview(slug){
      return `Inserts {{${slug}}}`
    },
    loadRecentVariables(){
      try {
        const raw = localStorage.getItem('recentVariableSlugs')
        if(raw){
          const arr = JSON.parse(raw)
          if(Array.isArray(arr)) this.recentVariables = arr.filter(s=>typeof s==='string')
        }
      } catch(_e){ /* ignore */ }
    },
    pushRecent(slug){
      if(!slug) return
      const set = [slug, ...this.recentVariables.filter(s=>s!==slug)]
      this.recentVariables = set.slice(0,8)
      try { localStorage.setItem('recentVariableSlugs', JSON.stringify(this.recentVariables)) } catch(_e){ }
    },
    loadPastePreferences() {
      try {
        const raw = localStorage.getItem('topicEditorNormalizePastedLineBreaks')
        if (raw === '0') this.normalizePastedLineBreaks = false
        if (raw === '1') this.normalizePastedLineBreaks = true
      } catch (_e) {
        this.normalizePastedLineBreaks = true
      }
    },
    persistPastePreferences() {
      try {
        localStorage.setItem('topicEditorNormalizePastedLineBreaks', this.normalizePastedLineBreaks ? '1' : '0')
      } catch (_e) {
      }
    },
    loadSpellcheckPreferences() {
      try {
        const raw = localStorage.getItem('topicEditorSpellcheckEnabled')
        if (raw === '0') {
          this.spellcheckEnabled = false
          return
        }
        if (raw === '1') {
          this.spellcheckEnabled = true
          return
        }
        // Default on for first-time users and persist immediately.
        this.spellcheckEnabled = true
        this.persistSpellcheckPreferences()
      } catch (_e) {
        this.spellcheckEnabled = true
      }
    },
    persistSpellcheckPreferences() {
      try {
        localStorage.setItem('topicEditorSpellcheckEnabled', this.spellcheckEnabled ? '1' : '0')
      } catch (_e) {
      }
    },
    toggleSpellcheck() {
      this.spellcheckEnabled = !this.spellcheckEnabled
      this.persistSpellcheckPreferences()
      if (this.editorMode === 'wysiwyg') {
        this.$nextTick(() => {
          this.$refs.richEditor?.setSpellcheck?.(this.spellcheckEnabled)
        })
      }
    },
    handleInsertVariable(){
      if(!this.selectedVariableSlug) return
      const slug = this.selectedVariableSlug
      this.insertVariableToken(slug)
      // Track recent before clearing selection
      this.pushRecent(slug)
      this.selectedVariableSlug = ''
    },
    insertVariableToken(slug, bounds = null) {
      const token = variableToken(slug)
      if (this.editorMode === 'markdown') {
        const ta = this.$refs.markdownEditor
        const start = bounds?.start ?? ta?.selectionStart ?? this.content.length
        const end = bounds?.end ?? ta?.selectionEnd ?? start
        this.content = this.content.slice(0, start) + token + this.content.slice(end)
        this.$nextTick(() => {
          ta?.focus()
          if (ta) {
            const cursor = start + token.length
            ta.setSelectionRange(cursor, cursor)
          }
        })
      } else if (this.editorMode === 'wysiwyg') {
        this.restoreWysiwygSelection()
        this.$refs.richEditor?.insertTextAtSelection(token)
      }
    },
    openCreateVariable() {
      let selectedText = ''
      this.createVariableBounds = null

      if (this.editorMode === 'markdown') {
        const ta = this.$refs.markdownEditor
        if (ta && ta.selectionStart !== ta.selectionEnd) {
          selectedText = this.content.slice(ta.selectionStart, ta.selectionEnd)
          this.createVariableBounds = { start: ta.selectionStart, end: ta.selectionEnd }
        }
      } else if (this.editorMode === 'wysiwyg') {
        this.captureWysiwygSelection()
        selectedText = this.$refs.richEditor?.getSelectedText() || ''
      }

      selectedText = selectedText.trim()
      if (!selectedText) {
        toast.error('Highlight text before creating a variable.')
        return
      }

      this.createVariableValue = selectedText
      this.createVariableForm = {
        name: selectedText.slice(0, 120),
        slug: generateVariableSlug(selectedText),
      }
      this.createVariableSlugAuto = true
      this.createVariableError = ''
      this.showCreateVariableModal = true
    },
    handleVariableNameInput() {
      if (this.createVariableSlugAuto) {
        this.createVariableForm.slug = generateVariableSlug(this.createVariableForm.name)
      }
    },
    handleVariableSlugInput() {
      this.createVariableSlugAuto = false
      this.createVariableForm.slug = sanitizeVariableSlug(this.createVariableForm.slug)
    },
    closeCreateVariableModal() {
      if (this.createVariableSaving) return
      this.showCreateVariableModal = false
      this.createVariableError = ''
      this.createVariableBounds = null
    },
    async submitCreateVariable() {
      if (this.createVariableSaving || !this.canCreateVariable) return

      this.createVariableSaving = true
      this.createVariableError = ''
      try {
        const validation = await validateVariableSlug(this.createVariableForm.slug)
        const slug = validation.available
          ? (validation.slug || validation.suggested || this.createVariableForm.slug)
          : validation.suggested
        if (!slug) throw new Error('Could not generate a unique variable slug.')

        const variable = await createVariable({
          name: this.createVariableForm.name.trim(),
          slug,
          description: '',
          initial_values: [{ value: this.createVariableValue, is_default: true }],
        })
        const createdSlug = variable.slug || slug
        if (!this.variableSlugs.includes(createdSlug)) {
          this.variableSlugs = [...this.variableSlugs, createdSlug].sort()
          this.filterVariables()
        }

        this.insertVariableToken(createdSlug, this.createVariableBounds)
        this.pushRecent(createdSlug)
        this.showCreateVariableModal = false
        this.createVariableBounds = null
        toast.success(`Variable created: ${createdSlug}`)
      } catch (error) {
        console.error('Failed to create variable', error)
        this.createVariableError = error?.message || 'Failed to create variable.'
      } finally {
        this.createVariableSaving = false
      }
    },
    openVariablesAdmin(){
      if(!this.$router) return
      const query = {}
      if(this.topicId) query.topicId = String(this.topicId)
      this.$router.push({ name: 'AdminVariables', query })
    },
    setSnapshot() {
      this.lastSaved = {
        title: this.title,
        content: this.content,
        frontmatter: this.frontmatter
      }
    },
    beforeUnloadHandler(e) {
      if (this.isDirty) {
        e.preventDefault()
        e.returnValue = '' // Required for Chrome to show prompt
      }
    },
    // Existing Links/Image helpers
    debounce(fn, delay = 300) {
      return (...args) => {
        clearTimeout(this._debounceTimer)
        this._debounceTimer = setTimeout(() => fn(...args), delay)
      }
    },
    async openExistingLinks() {
      this.linkInsertMode = 'existing'
      await this.fetchLinks()
    },
    async fetchLinks() {
      try {
        const qs = this.linkSearch ? `?search=${encodeURIComponent(this.linkSearch)}&include_usage=true` : '?include_usage=true'
        const data = await apiGet(`/api/links/${qs}`)
        this.availableLinks = data.links || []
      } catch (e) { console.error('Failed to fetch links', e) }
    },
    debouncedFetchLinks() {
      this.debounce(this.fetchLinks, 300)()
    },
    selectExistingLink(link) {
      this.selectedExistingLink = link
      this.linkText = link.title || link.reference_code || 'Link'
      this.linkUrl = link.url
    },
    async openTopicLinks() {
      this.linkInsertMode = 'topic'
      // Load the current topic's collections once so we can do the membership check
      if (this.topicId && this.currentTopicCollectionIds.length === 0) {
        try {
          const data = await apiGet(`/api/topics/${this.topicId}`)
          this.currentTopicCollectionIds = data.collection_ids || []
        } catch (e) { console.error('Failed to load current topic collections', e) }
      }
      if (this.topicSearch) await this.fetchTopics()
    },
    async fetchTopics() {
      try {
        this.availableTopics = await searchTopics(this.topicSearch)
      } catch (e) { console.error('Failed to search topics', e) }
    },
    debouncedFetchTopics() {
      this.debounce(this.fetchTopics, 300)()
    },
    selectTopicLink(topic) {
      this.selectedTopicLink = topic
      this.linkText = topic.title
      this.linkUrl = `/topics/${topic.id}/edit`
      // Warn if the linked topic shares no collection with the current topic
      const linkedIds = topic.collection_ids || []
      this.topicLinkWarning = this.topicId != null
        && this.currentTopicCollectionIds.length > 0
        && !linkedIds.some(id => this.currentTopicCollectionIds.includes(id))
    },
    async openExistingImages() {
      this.imageInsertMode = 'existing'
      await this.fetchImages()
      this.filterImages()
    },
    async fetchImages() {
      try {
        console.log('📥 Fetching images from /api/images')
        this.availableImages = await apiGet('/api/images')
        this.filteredImages = this.availableImages
        console.log(`✅ Fetched ${this.availableImages.length} images`)
      } catch (e) { 
        console.error('❌ Failed to fetch images', e) 
      }
    },
    filterImages() {
      const q = (this.imageSearch || '').toLowerCase()
      this.filteredImages = (this.availableImages || []).filter(img => !q || (img.filename || '').toLowerCase().includes(q))
    },
    imageDisplayUrl(img) {
      const resolved = getResolvedImageUrl(img, {
        apiBase: this.apiBase,
        apiBaseHost: this.apiBaseHost
      })
      console.debug(`🖼️ imageDisplayUrl for ${img.filename || 'unknown'}:`, { img, resolved })
      return resolved
    },
    formatImageSource(source) {
      const value = (source || 'local').toLowerCase()
      if (value === 'spaces') return 'Object storage'
      if (value === 'import') return 'Imported'
      return 'Local'
    },
    handleImageError(event, img){
      const element = event?.target
      if (element && img) {
        const currentSrc = element.getAttribute('src') || ''
        const retryResult = getRetryImageSrc(
          currentSrc,
          img,
          element?.dataset?.retryAttempted === '1',
          {
            apiBase: this.apiBase,
            apiBaseHost: this.apiBaseHost
          }
        )

        if (retryResult?.src) {
          if (retryResult.shouldMarkRetried && element?.dataset) {
            element.dataset.retryAttempted = '1'
          }
          setTimeout(() => {
            element.src = retryResult.src
          }, 120)
          return
        }
      }

      const placeholderSvg = 'data:image/svg+xml;base64,PHN2ZyB3aWR0aD0iNjQiIGhlaWdodD0iNjQiIHZpZXdCb3g9IjAgMCA2NCA2NCIgZmlsbD0ibm9uZSIgeG1sbnM9Imh0dHA6Ly93d3cudzMub3JnLzIwMDAvc3ZnIj4KPHJlY3Qgd2lkdGg9IjY0IiBoZWlnaHQ9IjY0IiByeD0iMTIiIGZpbGw9IiNGNUY2RjgiIHN0cm9rZT0iI0Q1RDZENSIgc3Ryb2tlLXdpZHRoPSIyIi8+Cjwvc3ZnPgo='
      event.target.src = placeholderSvg
      event.target.style.opacity = '0.5'
      event.target.title = '❌ Image not found'
    },
    selectExistingImage(img) {
      this.selectedExistingImage = img
      this.imageUrl = this.imageDisplayUrl(img)
      this.imageAlt = img.alt_text || ''
    },

    onImageUploadSelect(event) {
      const file = event.target.files && event.target.files[0]
      this.imageUploadFile = file || null
      this.imageUploadMessage = file ? `Selected ${file.name}` : ''
    },

    async uploadImageFile() {
      if (!this.imageUploadFile) return false
      this.imageUploadUploading = true
      this.imageUploadMessage = 'Uploading...'
      try {
        const formData = new FormData()
        formData.append('image', this.imageUploadFile)
        const { data: uploadData } = await axiosInstance.post('/api/images/upload', formData)

        // Refresh the list to get the complete record (proper public_url) from the backend
        await this.fetchImages()
        this.filterImages()

        const newImage = this.availableImages.find(img => img.filename === uploadData.filename)
        if (newImage) {
          this.imageUrl = newImage.public_url || newImage.file_path || uploadData.public_url
          this.selectedExistingImage = newImage
          if (!this.imageAlt) this.imageAlt = newImage.alt_text || ''
        } else {
          this.imageUrl = uploadData.public_url || uploadData.file_path
          if (!this.imageAlt) this.imageAlt = uploadData.alt_text || ''
        }
        this.imageUploadMessage = ''
        return Boolean(this.imageUrl)
      } catch (e) {
        console.error('Image upload failed', e)
        this.imageUploadMessage = `❌ Upload failed: ${e.message}`
        return false
      } finally {
        this.imageUploadUploading = false
      }
    },

    onLinkUploadSelect(event) {
      const file = event.target.files && event.target.files[0]
      this.linkUploadFile = file || null
      this.linkUploadMessage = file ? `Selected ${file.name}` : ''
    },

    async uploadLinkImage() {
      if (!this.linkUploadFile) return
      this.linkUploadUploading = true
      this.linkUploadMessage = 'Uploading...'
      try {
        const formData = new FormData()
        formData.append('image', this.linkUploadFile)
        const { data } = await axiosInstance.post('/api/images/upload', formData)
        // Use uploaded image URL as link target
        this.linkUrl = data.public_url || data.file_path
        if (!this.linkText) {
          this.linkText = data.alt_text || data.filename || 'Image'
        }
        this.linkUploadMessage = '✅ Upload successful. Inserting link...'
        
        // Auto-insert the link immediately after upload
        this.$nextTick(() => {
          this.restoreWysiwygSelection()
          this.insertLink()
        })
      } catch (e) {
        console.error('Upload failed', e)
        this.linkUploadMessage = `❌ Upload failed: ${e.message}`
      } finally {
        this.linkUploadUploading = false
      }
    },
    async saveTopic() {
      console.log('[saveTopic] Saving topic...', {
        topicId: this.topicId,
        titleLength: this.title?.length,
        contentLength: this.content?.length,
        editorMode: this.editorMode
      })

      if (!this.title.trim()) {
        console.warn('[saveTopic] Title is empty, returning early')
        return
      }

      try {
        if (this.editorMode === 'wysiwyg') {
          try {
            this.$refs.richEditor?.normalizeStyledListGroups?.()
          } catch (e) {
            console.warn('[saveTopic] Error normalizing styled list groups:', e)
          }
          this.updateContentFromWysiwyg()
        }
      } catch (e) {
        console.error('[saveTopic] Error during WYSIWYG processing:', e)
      }
      
      this.isSaving = true
      this.saveSuccess = null
      
      try {
        const contentWithUploadedImages = await uploadInlineImageDataUrls(
          this.content,
          image => this.uploadInlineImageData(image)
        )
        if (contentWithUploadedImages !== this.content) {
          this.content = contentWithUploadedImages
          if (this.editorMode === 'wysiwyg') {
            await this._initWysiwygContent()
          }
        }

        const payload = {
          title: this.title,
          content: contentWithUploadedImages,
          frontmatter: this.frontmatter
        }

        if (this.topicId) {
          await this.$refs.topicTagEditor?.flush()
        }
        
        console.log('[saveTopic] Sending payload:', {
          method: this.topicId ? 'PUT' : 'POST',
          endpoint: this.topicId ? `/api/topics/${this.topicId}` : '/api/topics/',
          payloadSize: JSON.stringify(payload).length,
          titleLength: payload.title.length,
          contentLength: payload.content.length
        })
        
        let response
        try {
          if (this.topicId) {
            // Update existing topic
            console.log('[saveTopic] Calling apiPut for topic', this.topicId)
            response = await apiPut(`/api/topics/${this.topicId}`, payload)
          } else {
            // Create new topic
            console.log('[saveTopic] Calling apiPost for new topic')
            response = await apiPost('/api/topics/', payload)
          }
        } catch (apiError) {
          console.error('[saveTopic] API Error:', apiError)
          throw apiError
        }
        
        console.log('[saveTopic] Response received:', { id: response?.id })
        
        const result = response
        
        if (!this.topicId && result.id) {
          // New topic created, emit the full result so parent can preserve content
          this.$emit('update:topicId', result)
        } else {
          // Existing topic updated
          this.$emit('save', result)
        }
        
        this.saveSuccess = this.topicId ? 'Topic updated successfully!' : 'Topic created successfully!'
        console.log('[saveTopic] Success:', this.saveSuccess)
        
        // Update snapshot immediately so navigation (manual or automated) won't prompt
        this.setSnapshot()
        
        // Clear success message after 5 seconds
        setTimeout(() => { 
          this.saveSuccess = null
        }, 5000)
        return result
        
      } catch (error) {
        console.error('[saveTopic] Caught error:', error, {
          message: error?.message,
          stack: error?.stack
        })
        try {
          const { toast } = await import('@/composables/useToast')
          const msg = error?.message || 'Unknown error'
          console.log('[saveTopic] Showing error toast:', msg)
          toast.error('Failed to save topic. Error: ' + msg)
        } catch (_e) {
          console.error('[saveTopic] Failed to show toast:', _e)
        }
      } finally {
        console.log('[saveTopic] Finally block - setting isSaving to false')
        this.isSaving = false
      }
    },

    insertMarkdown(before, after) {
      const textarea = this.$refs.markdownEditor
      if (!textarea) return
      
      const start = textarea.selectionStart
      const end = textarea.selectionEnd
      const selectedText = textarea.value.substring(start, end)
      const replacement = before + selectedText + after
      
      textarea.value = textarea.value.substring(0, start) + replacement + textarea.value.substring(end)
      this.content = textarea.value
      
      // Reset cursor position
      const newCursorPos = start + before.length + selectedText.length + after.length
      this.$nextTick(() => {
        textarea.focus()
        textarea.setSelectionRange(newCursorPos, newCursorPos)
      })
    },

    insertListMarkdown(type, level = 1, numbering = 'restart') {
      const textarea = this.$refs.markdownEditor
      if (!textarea) return

      const safeLevel = Math.max(1, Number(level) || 1)
      const indent = '    '.repeat(safeLevel - 1)
      const previousListItem = type === 'ordered' && numbering === 'continue'
        ? textarea.value.slice(0, textarea.selectionStart).split('\n').reverse().find(line => {
            const match = line.match(/^(\s*)(\d+)\.\s+/)
            return match && match[1].length === indent.length
          })
        : null
      const previousNumber = previousListItem?.match(/^\s*(\d+)\.\s+/)
      const startNumber = previousNumber ? Number(previousNumber[1]) + 1 : 1
      const marker = type === 'ordered' ? `${startNumber}. ` : '- '
      const prefix = `${indent}${marker}`
      const start = textarea.selectionStart
      const end = textarea.selectionEnd
      const selectedText = textarea.value.substring(start, end)

      const replacement = selectedText
        ? selectedText
            .split('\n')
            .map(line => (line ? `${prefix}${line}` : line))
            .join('\n')
        : prefix

      textarea.value = textarea.value.substring(0, start) + replacement + textarea.value.substring(end)
      this.content = textarea.value

      const newCursorPos = start + replacement.length
      this.$nextTick(() => {
        textarea.focus()
        textarea.setSelectionRange(newCursorPos, newCursorPos)
      })
    },

    insertMarkdownTableFromPrompt() {
      const rowsInput = window.prompt('Number of rows (including header row):', '3')
      if (rowsInput === null) return
      const colsInput = window.prompt('Number of columns:', '3')
      if (colsInput === null) return

      const rows = Number.parseInt(rowsInput, 10)
      const cols = Number.parseInt(colsInput, 10)
      if (!Number.isFinite(rows) || !Number.isFinite(cols)) return

      this.insertMarkdownTable(rows, cols)
    },

    insertMarkdownTable(rows = 3, cols = 3) {
      const textarea = this.$refs.markdownEditor
      if (!textarea) return

      const rowCount = Math.max(2, Math.min(20, Number(rows) || 3))
      const colCount = Math.max(1, Math.min(12, Number(cols) || 3))

      const headerCells = Array.from({ length: colCount }, (_, idx) => `Column ${idx + 1}`)
      const separatorCells = Array.from({ length: colCount }, () => '---')
      const bodyRowCount = Math.max(1, rowCount - 1)
      const bodyRows = Array.from({ length: bodyRowCount }, () => Array.from({ length: colCount }, () => ''))

      const lines = [
        `| ${headerCells.join(' | ')} |`,
        `| ${separatorCells.join(' | ')} |`,
        ...bodyRows.map(cells => `| ${cells.join(' | ')} |`)
      ]

      const tableMarkdown = `${lines.join('\n')}\n`
      const start = textarea.selectionStart
      const end = textarea.selectionEnd
      const prefix = start > 0 && !textarea.value.slice(0, start).endsWith('\n') ? '\n\n' : ''
      const suffix = end < textarea.value.length && !textarea.value.slice(end).startsWith('\n') ? '\n\n' : '\n'
      const replacement = `${prefix}${tableMarkdown}${suffix}`

      textarea.value = textarea.value.substring(0, start) + replacement + textarea.value.substring(end)
      this.content = textarea.value

      const caretPos = start + prefix.length + tableMarkdown.length
      this.$nextTick(() => {
        textarea.focus()
        textarea.setSelectionRange(caretPos, caretPos)
      })
    },

    clearMarkdownFormatting() {
      const textarea = this.$refs.markdownEditor
      if (!textarea) return

      const start = textarea.selectionStart
      const end = textarea.selectionEnd
      if (start === end) return

      const selectedText = textarea.value.substring(start, end)
      const replacement = this.stripMarkdownFormatting(selectedText)

      textarea.value = textarea.value.substring(0, start) + replacement + textarea.value.substring(end)
      this.content = textarea.value

      this.$nextTick(() => {
        textarea.focus()
        textarea.setSelectionRange(start, start + replacement.length)
      })
    },

    stripMarkdownFormatting(text) {
      return String(text || '')
        .replace(/!\[([^\]]*)\]\([^)]+\)/g, '$1')
        .replace(/\[([^\]]+)\]\([^)]+\)/g, '$1')
        .replace(/`([^`]+)`/g, '$1')
        .replace(/(\*\*|__)(.*?)\1/g, '$2')
        .replace(/(\*|_)(.*?)\1/g, '$2')
        .replace(/~~(.*?)~~/g, '$1')
        .replace(/^#{1,6}\s+/gm, '')
        .replace(/^>\s?/gm, '')
        .replace(/^\s*[-*+]\s+/gm, '')
        .replace(/^\s*\d+\.\s+/gm, '')
        .replace(/<[^>]+>/g, '')
    },

    execCommand(command, value = null) {
      if (this.editorMode === 'wysiwyg') {
        this.$refs.richEditor?.exec(command, value)
      }
    },

    onWysiwygInput() {
      if (this.wysiwygUpdateTimeout) {
        clearTimeout(this.wysiwygUpdateTimeout)
      }
      this.wysiwygUpdateTimeout = setTimeout(() => {
        this.updateContentFromWysiwyg()
      }, 300)
    },

    insertLink() {
      if (!this.linkText || !this.linkUrl) return
      
      const linkMarkdown = `[${this.linkText}](${this.linkUrl})`
      
      if (this.editorMode === 'markdown') {
        this.insertMarkdown(linkMarkdown, '')
      } else if (this.editorMode === 'wysiwyg') {
        this.restoreWysiwygSelection()
        const editor = this.$refs.richEditor?.getEditorEl()
        if (editor) {
          const selection = window.getSelection()
          let insertedAtCaret = false

          if (selection && selection.rangeCount > 0) {
            const range = selection.getRangeAt(0)
            if (editor.contains(range.startContainer)) {
              const anchor = document.createElement('a')
              anchor.href = this.linkUrl
              anchor.textContent = this.linkText
              anchor.target = '_blank'
              anchor.rel = 'noopener noreferrer'

              range.deleteContents()
              range.insertNode(anchor)
              range.setStartAfter(anchor)
              range.collapse(true)
              selection.removeAllRanges()
              selection.addRange(range)
              insertedAtCaret = true
            }
          }

          if (!insertedAtCaret) {
            const anchor = document.createElement('a')
            anchor.href = this.linkUrl
            anchor.textContent = this.linkText
            anchor.target = '_blank'
            anchor.rel = 'noopener noreferrer'
            editor.appendChild(anchor)
            editor.appendChild(document.createTextNode(' '))
          }

          this.updateContentFromWysiwyg()
        }
      }
      
      // Reset modal
      this.linkText = ''
      this.linkUrl = ''
      this.selectedExistingLink = null
      this.selectedTopicLink = null
      this.topicLinkWarning = false
      this.savedWysiwygRange = null
      this.showLinkModal = false
    },

    async insertImage() {
      if (this.imageInsertMode === 'upload' && this.imageUploadFile) {
        if (this.imageUploadUploading) return
        const uploaded = await this.uploadImageFile()
        if (!uploaded) return
      }
      if (!this.imageUrl) return
      const alt = (this.imageAlt || '').trim()
      const htmlAlt = alt.replace(/&/g, '&amp;').replace(/"/g, '&quot;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      const caption = (this.imageCaption || '').trim()
      const imageMarkdown = caption
        ? `![${alt}](${this.imageUrl})\n\n${caption}`
        : `![${alt}](${this.imageUrl})`
      
      if (this.editorMode === 'markdown') {
        this.insertMarkdown(imageMarkdown, '')
      } else if (this.editorMode === 'wysiwyg') {
        this.restoreWysiwygSelection()
        const escapedCaption = caption
          .replace(/&/g, '&amp;')
          .replace(/</g, '&lt;')
          .replace(/>/g, '&gt;')
          .replace(/"/g, '&quot;')
        const imgHtml = caption
          ? `<p><img src="${this.imageUrl}" alt="${htmlAlt}" /></p><p>${escapedCaption}</p>`
          : `<img src="${this.imageUrl}" alt="${htmlAlt}" />`
        document.execCommand('insertHTML', false, imgHtml)
        this.updateContentFromWysiwyg()
      }
      
      // Reset modal
      this.imageUrl = ''
      this.imageAlt = ''
      this.imageCaption = ''
      this.selectedExistingImage = null
      this.imageUploadFile = null
      this.imageUploadMessage = ''
      this.savedWysiwygRange = null
      this.imageInsertMode = 'url'
      this.resetImageUploadState()
      this.showImageModal = false
    },

    openSnippetSelector() {
      this.captureWysiwygSelection()
      this.showSnippetSelector = true
    },

    insertSnippet(snippet) {
      this.showSnippetSelector = false
      const placeholder = this._buildSnippetPlaceholder(snippet)

      if (this.editorMode === 'wysiwyg') {
        this.restoreWysiwygSelection()
        document.execCommand('insertHTML', false, placeholder)
        this.updateContentFromWysiwyg()
      } else {
        // In markdown mode, insert as raw HTML block; blank lines ensure block-level treatment
        const ta = this.$refs.markdownEditor
        if (ta) {
          const start = ta.selectionStart
          const before = this.content.slice(0, start)
          const after = this.content.slice(start)
          this.content = before + '\n\n' + placeholder + '\n\n' + after
        } else {
          this.content += '\n\n' + placeholder + '\n\n'
        }
      }
      this.savedWysiwygRange = null
    },

    _rawMarkdownToHtml() {
      // Renders this.content to HTML keeping sd-snippet-ref wrappers intact (for WYSIWYG init).
      // Unlike renderedMarkdown, does NOT strip snippet wrappers so htmlToMarkdown can round-trip them.
      // Strip Pandoc-style image size attributes so they don't appear as literal text.
      const content = (this.content || '').replace(/(\!\[[^\]]*\]\([^)]+\))\{[^}]*\}/g, '$1')
      return sanitizeHtml(marked.parse(content, { breaks: false, gfm: true, html: true }))
    },

    async _initWysiwygContent() {
      // Parse markdown → HTML, then re-expand any snippet stubs into full visual placeholders.
      const html = this._rawMarkdownToHtml()
      const tmp = document.createElement('div')
      tmp.innerHTML = html

      const els = [...tmp.querySelectorAll('.sd-snippet-ref[data-snippet-id]')]
      if (els.length > 0) {
        // Fetch snippet data for every referenced ID (cache to avoid redundant requests).
        if (!this._snippetCache) this._snippetCache = {}
        const ids = [...new Set(els.map(el => parseInt(el.dataset.snippetId)))]
        await Promise.all(ids.map(async id => {
          if (!this._snippetCache[id]) {
            try { this._snippetCache[id] = await getSnippet(id) }
            catch (e) { console.warn(`Could not load snippet ${id}`, e) }
          }
        }))

        // Replace each stub/stale placeholder with a fresh full visual block.
        els.forEach(el => {
          const id = parseInt(el.dataset.snippetId)
          const snippet = this._snippetCache?.[id]
          if (snippet) {
            el.insertAdjacentHTML('afterend', this._buildSnippetPlaceholder(snippet))
          } else {
            el.insertAdjacentHTML('afterend',
              `<div class="sd-snippet-ref" data-snippet-id="${id}" contenteditable="false" style="border:2px dashed #205493;border-radius:6px;margin:0.5rem 0;padding:0.4rem 0.75rem;color:#205493;font-style:italic;">📑 Snippet #${id}</div>`)
          }
          el.remove()
        })
      }

      this.$refs.richEditor?.setContent(tmp.innerHTML)
    },

    async _renderPreview() {
      // Build a base render from renderedMarkdown (handles image renderer, warnings, etc.)
      // then re-expand snippet stubs and apply audience-tag filtering.
      let html = this.renderedMarkdown  // stubs already stripped by renderedMarkdown

      // Re-parse from content to get the raw stubs back, then process them
      const rawHtml = this._rawMarkdownToHtml()
      const tmp = document.createElement('div')
      tmp.innerHTML = rawHtml

      const els = [...tmp.querySelectorAll('.sd-snippet-ref[data-snippet-id]')]
      if (els.length === 0) {
        this.previewHtml = sanitizeHtml(html)
        return
      }

      // Ensure snippet data is cached
      if (!this._snippetCache) this._snippetCache = {}
      const ids = [...new Set(els.map(el => parseInt(el.dataset.snippetId)))]
      await Promise.all(ids.map(async id => {
        if (!this._snippetCache[id]) {
          try { this._snippetCache[id] = await getSnippet(id) }
          catch (e) { console.warn(`Could not load snippet ${id}`, e) }
        }
      }))

      // Apply tag filtering: expand visible snippets, remove hidden ones
      const selected = new Set(this.selectedTagIds.map(Number))
      els.forEach(el => {
        const id = parseInt(el.dataset.snippetId)
        const snippet = this._snippetCache?.[id]
        if (!snippet) { el.remove(); return }

        const snippetTagIds = snippet.tags?.map(t => t.id) || []
        // Untagged = universal; tagged = only if a tag matches
        const visible = snippetTagIds.length === 0 || snippetTagIds.some(tid => selected.has(tid))
        if (visible) {
          const bodyHtml = snippet.content ? marked.parse(snippet.content) : ''
          const frag = document.createElement('div')
          frag.innerHTML = sanitizeHtml(bodyHtml)
          el.replaceWith(...Array.from(frag.childNodes))
        } else {
          el.remove()
        }
      })

      // Merge the snippet-processed HTML back over the base rendered HTML.
      // The base (renderedMarkdown) already has image warnings appended;
      // rebuild from the processed tmp and re-append those warnings.
      const base = document.createElement('div')
      base.innerHTML = sanitizeHtml(html)
      // Remove any leftover stripped stubs from the base (renderedMarkdown stripped them)
      // and replace body with tmp's output + re-append warning banners
      const warnings = [...base.querySelectorAll('.image-warning')]
      let finalHtml = tmp.innerHTML
      warnings.forEach(w => { finalHtml += w.outerHTML })
      this.previewHtml = sanitizeHtml(finalHtml)
    },

    _buildSnippetPlaceholder(snippet) {
      const wrapper = document.createElement('div')
      wrapper.className = 'sd-snippet-ref'
      wrapper.dataset.snippetId = String(snippet.id)
      wrapper.dataset.tagIds = (snippet.tags || []).map(t => t.id).join(',')
      wrapper.setAttribute('contenteditable', 'false')
      wrapper.style.cssText = 'border:2px dashed #205493;border-radius:6px;margin:0.5rem 0;overflow:hidden;'
      const header = document.createElement('div')
      header.className = 'sd-snippet-header'
      header.style.cssText = 'background:#e8eef7;color:#205493;padding:0.2rem 0.75rem;font-size:0.8rem;font-style:italic;user-select:none;'
      header.append('📑 Snippet: ')
      const title = document.createElement('strong')
      title.textContent = snippet.title || ''
      header.append(title)
      if (snippet.tags?.length) header.append(' — ' + snippet.tags.map(t => t.name).join(', '))
      const body = document.createElement('div')
      body.className = 'sd-snippet-body'
      body.style.cssText = 'padding:0.25rem 0.75rem;'
      body.innerHTML = sanitizeHtml(snippet.content ? marked.parse(snippet.content) : '<em>(empty snippet)</em>')
      wrapper.append(header, body)
      return wrapper.outerHTML
    },

    openCreateSnippet() {
      // Capture selection before modal opens (losing focus clears it)
      let selectedText = ''
      this.createSnippetBounds = null
      if (this.editorMode === 'markdown') {
        const ta = this.$refs.markdownEditor
        if (ta && ta.selectionStart !== ta.selectionEnd) {
          selectedText = this.content.slice(ta.selectionStart, ta.selectionEnd)
          this.createSnippetBounds = { start: ta.selectionStart, end: ta.selectionEnd }
        }
      } else if (this.editorMode === 'wysiwyg') {
        selectedText = window.getSelection()?.toString() || ''
        this.captureWysiwygSelection()
      }
      this.createSnippetForm = {
        title: '',
        content: selectedText ? sanitizeHtml(marked.parse(selectedText)) : ''
      }
      this.createSnippetError = ''
      this.showCreateSnippetModal = true
    },

    async submitCreateSnippet() {
      if (!this.createSnippetForm.title.trim()) return
      this.createSnippetSaving = true
      this.createSnippetError = ''
      try {
        const content = this.htmlToMarkdown(this.createSnippetForm.content)
        const snippet = await createSnippet({
          title: this.createSnippetForm.title.trim(),
          content
        })
        const placeholder = this._buildSnippetPlaceholder(snippet)
        const bounds = this.createSnippetBounds
        if (this.editorMode === 'wysiwyg') {
          this.restoreWysiwygSelection()
          document.execCommand('insertHTML', false, placeholder)
          this.updateContentFromWysiwyg()
        } else if (bounds) {
          // Replace selected text with the snippet placeholder
          const before = this.content.slice(0, bounds.start)
          const after = this.content.slice(bounds.end)
          this.content = before + '\n\n' + placeholder + '\n\n' + after
        } else {
          this.insertSnippet(snippet)
          return  // insertSnippet handles modal-close-equivalent
        }
        this.showCreateSnippetModal = false
        this.createSnippetForm = { title: '', content: '' }
        this.createSnippetBounds = null
      } catch (e) {
        console.error('Failed to create snippet', e)
        this.createSnippetError = 'Error saving snippet.'
      } finally {
        this.createSnippetSaving = false
      }
    },

    async openEditSnippet(snippetId) {
      this.editSnippetError = ''
      try {
        const snippet = await getSnippet(snippetId)
        this.editSnippetData = { id: snippet.id, title: snippet.title, content: snippet.content || '', tags: snippet.tags || [] }
        this.showEditSnippetModal = true
      } catch (e) {
        console.error('Failed to load snippet', e)
        this.editSnippetError = 'Failed to load snippet. Please try again.'
      }
    },

    async submitEditSnippet() {
      if (!this.editSnippetData?.title?.trim()) return
      this.editSnippetSaving = true
      this.editSnippetError = ''
      try {
        const updated = await updateSnippet(this.editSnippetData.id, {
          title: this.editSnippetData.title.trim(),
          content: this.editSnippetData.content
        })
        // Update the snippet cache so _initWysiwygContent / _renderPreview pick up the new data.
        if (!this._snippetCache) this._snippetCache = {}
        this._snippetCache[updated.id] = { ...updated, tags: this.editSnippetData.tags }

        // Refresh the visible editor so the updated snippet content is shown immediately.
        if (this.editorMode === 'wysiwyg') {
          await this._initWysiwygContent()
        } else if (this.editorMode === 'preview') {
          await this._renderPreview()
        }

        this.showEditSnippetModal = false
        this.editSnippetData = null
      } catch (e) {
        console.error('Failed to update snippet', e)
        this.editSnippetError = 'Error saving snippet.'
      } finally {
        this.editSnippetSaving = false
      }
    },

    removeSnippetFromContent(snippetId) {
      const rx = new RegExp(
        `\\n*<div class="sd-snippet-ref" data-snippet-id="${snippetId}"[\\s\\S]*?</div>\\s*</div>\\n*`,
        'g'
      )
      this.content = this.content.replace(rx, '\n')
    },

    onRichEditorUpdate(html) {
      const md = this.htmlToMarkdown(html)
      if (html && (html.includes('<ul') || html.includes('<ol'))) {
        console.group('[TopicEditor] List HTML → Markdown')
        console.log('HTML in:', html)
        console.log('MD out:', md)
        console.groupEnd()
      }
      if (md !== this.content) {
        this.content = md
      }
    },

    updateContentFromWysiwyg() {
      const html = this.$refs.richEditor?.getContent()
      if (html !== undefined) {
        const md = this.htmlToMarkdown(html)
        if (md !== this.content) {
          this.content = md
        }
      }
    },

    htmlToMarkdown(html) {
      return htmlToMarkdown(html)
    },

    async uploadInlineImageData({ mimeType, extension, base64 }) {
      const binary = atob(base64)
      const bytes = Uint8Array.from(binary, character => character.charCodeAt(0))
      const formData = new FormData()
      formData.append(
        'image',
        new Blob([bytes], { type: mimeType }),
        `embedded-image.${extension}`
      )

      const { data: uploaded } = await axiosInstance.post('/api/images/upload', formData)
      const publicUrl = uploaded.public_url || uploaded.file_path
      if (!publicUrl) {
        throw new Error('Image upload succeeded but no image URL was returned.')
      }
      return publicUrl
    },

    async uploadAndInsertEditorImage(imageFile) {
      const extensionByMime = {
        'image/png': '.png',
        'image/jpeg': '.jpg',
        'image/jpg': '.jpg',
        'image/gif': '.gif',
        'image/bmp': '.bmp',
        'image/x-ms-bmp': '.bmp',
        'image/webp': '.webp',
        'image/svg+xml': '.svg',
      }
      const allowedExtension = imageFile.name?.match(/\.(png|jpe?g|gif|bmp|webp|svg)$/i)?.[0]
      const extension = imageFile.type ? extensionByMime[imageFile.type] : allowedExtension
      if (!extension) {
        throw new Error('Use a PNG, JPEG, GIF, BMP, WebP, or SVG image.')
      }

      const baseName = imageFile.name?.replace(/\.[^.]+$/, '') || `editor_image_${Date.now()}`
      const formData = new FormData()
      formData.append('image', imageFile, `${baseName}${extension}`)

      const { data: uploaded } = await axiosInstance.post('/api/images/upload', formData)
      const src = uploaded.public_url || uploaded.file_path
      if (!src) throw new Error('Upload succeeded but no image URL was returned.')

      const inserted = this.$refs.richEditor?.insertImageAtSelection(src, uploaded.alt_text || '')
      if (!inserted) throw new Error('The image uploaded, but could not be inserted into the editor.')
    },

    async handleWysiwygPaste(event) {
      const clipboard = event.clipboardData
      if (!clipboard) return

      const items = Array.from(clipboard.items || [])
      const imageItem = items.find(item => (item.type || '').startsWith('image/'))
      if (imageItem) {
        event.preventDefault()
        const imageFile = imageItem.getAsFile()
        if (!imageFile) {
          toast.error('Could not read the pasted image.')
          return
        }

        try {
          await this.uploadAndInsertEditorImage(imageFile)
        } catch (error) {
          console.error('Image paste upload failed', error)
          toast.error(`Could not add pasted image: ${error.message}`)
        }
        return
      }

      event.preventDefault()
      const text = clipboard.getData('text/plain')
      const nextText = this.normalizePastedLineBreaks ? this.normalizeSoftWrappedPastedText(text) : text
      document.execCommand('insertText', false, nextText)
      this.onWysiwygInput()
    },

    async handleWysiwygDrop(event) {
      const files = Array.from(event.dataTransfer?.files || [])
      const imageFiles = files.filter(file => file.type.startsWith('image/'))
      if (!files.length) return

      const rejectedCount = files.length - imageFiles.length
      if (rejectedCount > 0) {
        toast.error('Only image files can be dropped into the editor.')
      }

      for (const imageFile of imageFiles) {
        try {
          await this.uploadAndInsertEditorImage(imageFile)
        } catch (error) {
          console.error('Image drop upload failed', error)
          toast.error(`Could not add ${imageFile.name || 'dropped image'}: ${error.message}`)
        }
      }
    },

    handleWysiwygKeydown(event) {
      // Handle keyboard shortcuts
      if (event.ctrlKey || event.metaKey) {
        switch (event.key) {
          case 'b':
            event.preventDefault()
            this.execCommand('bold')
            break
          case 'i':
            event.preventDefault()
            this.execCommand('italic')
            break
        }
      }
    }
  }
}
</script>

<style>
.topic-editor {
  --topic-editor-offset: calc(var(--header-height, 0px) + var(--ticker-height, 0px));
  padding: 1rem;
  min-height: calc(100dvh - var(--topic-editor-offset));
  height: auto;
  overflow: visible;
  box-sizing: border-box;
}

.editor-container {
  min-height: calc(100dvh - var(--topic-editor-offset) - 2rem);
  height: auto;
  display: flex;
  flex-direction: column;
}

.editor-content {
  flex: 1 0 auto;
  min-height: 58vh;
  overflow: visible;
}

.markdown-editor,
.wysiwyg-editor,
.preview-mode {
  height: auto;
  min-height: 58vh;
  display: flex;
  flex-direction: column;
}

.topic-editor .rte-wysiwyg-editor {
  height: auto;
  min-height: 0;
}

.topic-editor .rte-wysiwyg-editor > .wysiwyg-content {
  flex: 1 1 0;
  height: auto;
  min-height: 58vh;
  overflow: visible;
}

.preview-audience-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.4rem;
  background: #f0f4ff;
  border: 1px solid #c5d3f0;
  border-radius: 6px;
  padding: 0.5rem 0.75rem;
  margin-bottom: 0.75rem;
  font-size: 0.85rem;
}
.preview-audience-label { font-weight: 600; color: #205493; white-space: nowrap; }
.preview-tag-check {
  display: flex; align-items: center; gap: 0.25rem; cursor: pointer;
  background: #fff; border: 1px solid #c5d3f0; border-radius: 10px;
  padding: 0.15rem 0.5rem;
}
.preview-tag-check input { cursor: pointer; }
.preview-audience-hint { color: #6c757d; font-size: 0.78rem; width: 100%; margin-top: 0.1rem; }

/* Variable insertion UI */
.variable-insert { display:flex; gap:.4rem; align-items:center; margin-top:.4rem; flex-wrap:wrap; }
.variable-insert select { padding:.25rem .4rem; font-size:.7rem; }
.var-insert-label { font-size:.6rem; text-transform:uppercase; letter-spacing:.5px; color:#475569; }
.editor-controls-row { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: .75rem; }
.editor-controls-row .editor-mode-toggle { margin-bottom: 1rem; }
.paste-options { margin: 0 0 1rem auto; }
.paste-option-label { display: inline-flex; align-items: center; gap: .4rem; font-size: .9rem; color: #475569; }
.paste-option-label input[type="checkbox"] { width: 1rem; height: 1rem; flex: 0 0 1rem; margin: 0; padding: 0; }

/* Editor mode segmented control */

/* Page heading */
.page-heading {
  margin-top: 0;
  margin-bottom: 1.5rem;
  color: #1f2937;
  font-size: 1.5rem;
}

/* Guidance text for new topics */
.guidance-text {
  background: #f8f9fa;
  border-left: 4px solid #205493;
  border-radius: .75rem;
  padding: 1rem;
  margin-bottom: 1.5rem;
  color: #495057;
  font-size: 0.95rem;
  line-height: 1.5;
}

/* Form styling */
.form-group {
  margin-bottom: 1.5rem;
}

.form-group label {
  display: block;
  margin-bottom: 0.5rem;
  font-weight: 600;
  color: #495057;
  font-size: 14px;
}

.form-input {
  width: 100%;
  padding: 0.75rem;
  border: 1px solid #dee2e6;
  border-radius: 4px;
  font-size: 16px;
  line-height: 1.5;
  box-sizing: border-box;
  background: white;
  transition: border-color 0.2s ease, box-shadow 0.2s ease;
}

.form-input:focus {
  outline: none;
  border-color: #205493;
  box-shadow: 0 0 0 2px rgba(32, 84, 147, 0.1);
}

.title-input {
  font-weight: 500;
}

/* Editor content styling */
.markdown-textarea {
  width: 100%;
  min-height: 58vh;
  height: auto;
  padding: 1.25rem;
  border: 1px solid #dee2e6;
  border-radius: 4px;
  font-family: 'Courier New', 'Monaco', 'Menlo', monospace;
  font-size: 14px;
  line-height: 1.6;
  background: white;
  resize: none;
  overflow-y: hidden;
  box-sizing: border-box;
  transition: border-color 0.2s ease, box-shadow 0.2s ease;
}

.markdown-textarea:focus {
  outline: none;
  border-color: #205493;
  box-shadow: 0 0 0 2px rgba(32, 84, 147, 0.1);
}

.wysiwyg-content {
  width: 100%;
  position: relative;
  isolation: isolate;
  min-height: 0;
  height: 100%;
  padding: 1.25rem;
  border: 1px solid #dee2e6;
  border-radius: 4px;
  font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', 'Helvetica Neue', Arial, sans-serif;
  font-size: 14px;
  line-height: 1.6;
  background: white;
  overflow-y: auto;
  cursor: text;
  box-sizing: border-box;
  transition: border-color 0.2s ease, box-shadow 0.2s ease;
}
/* Visual paragraph separation (mirrors published KB CSS) */
.wysiwyg-content p { margin: 0 0 1rem 0; line-height: 1.7; }
.wysiwyg-content p:last-child { margin-bottom: 0; }
.wysiwyg-content p:has(img[data-sd-image-wrapping="watermark"]),
.preview-content p:has(img[data-sd-image-wrapping="watermark"]),
.topic-preview-content p:has(img[data-sd-image-wrapping="watermark"]) {
  position: relative;
  z-index: auto;
}
.topic-preview-content { isolation: isolate; }
.wysiwyg-content ul,
.wysiwyg-content ol,
.preview-content ul,
.preview-content ol {
  margin: 0 0 1rem 0;
  padding-left: 1.5rem;
}
.wysiwyg-content li > ul,
.wysiwyg-content li > ol,
.preview-content li > ul,
.preview-content li > ol {
  margin: 0.25rem 0 0;
}
.wysiwyg-content ul,
.preview-content ul {
  list-style-type: disc;
}
.wysiwyg-content ul ul,
.preview-content ul ul {
  list-style-type: circle;
}
.wysiwyg-content ul ul ul,
.preview-content ul ul ul {
  list-style-type: square;
}
.wysiwyg-content ul ul ul ul,
.preview-content ul ul ul ul {
  list-style-type: disc;
}
.wysiwyg-content ol,
.preview-content ol {
  list-style-type: decimal;
}
.wysiwyg-content ol ol,
.preview-content ol ol {
  list-style-type: lower-alpha;
}
.wysiwyg-content ol ol ol,
.preview-content ol ol ol {
  list-style-type: lower-roman;
}
.wysiwyg-content ol ol ol ol,
.preview-content ol ol ol ol {
  list-style-type: upper-alpha;
}

.wysiwyg-content:focus {
  outline: none;
  border-color: #205493;
  box-shadow: 0 0 0 2px rgba(32, 84, 147, 0.1);
}

/* Preview area (when user selects Preview mode) */
.preview-mode .preview-content p { margin: 0 0 1rem 0; line-height: 1.7; }
.preview-mode .preview-content p:last-child { margin-bottom: 0; }
.preview-content p:has(> img[style*="float"]) { display: contents; }
.preview-content p:has(> img[style*="float"]) > br { display: none; }
.preview-content img {
  max-width: 100%;
  height: auto;
}
.preview-content img[data-sd-image-wrapping="none"] {
  display: block;
}
.preview-content img[data-sd-image-alignment="left"][data-sd-image-wrapping="none"] {
  margin-left: 0;
  margin-right: auto;
}
.preview-content img[data-sd-image-alignment="center"][data-sd-image-wrapping="none"] {
  margin-left: auto;
  margin-right: auto;
}
.preview-content img[data-sd-image-alignment="right"][data-sd-image-wrapping="none"] {
  margin-left: auto;
  margin-right: 0;
}
.preview-content img[style*="float"] {
  max-width: min(45%, 320px);
  height: auto;
  margin: 0 12px 8px;
}

.preview-content {
  position: relative;
  isolation: isolate;
  height: 100%;
  min-height: 0;
  overflow: auto;
}

.preview-content table,
.wysiwyg-content table {
  width: 100%;
  border-collapse: collapse;
  margin: 1rem 0;
}

.preview-content th,
.preview-content td,
.wysiwyg-content th,
.wysiwyg-content td {
  border: 1px solid #dee2e6;
  padding: 0.5rem;
  vertical-align: top;
}

.preview-content th,
.wysiwyg-content th {
  background: #f8f9fa;
  font-weight: 600;
}

.preview-content th[align='left'],
.preview-content td[align='left'],
.wysiwyg-content th[align='left'],
.wysiwyg-content td[align='left'] {
  text-align: left;
}

.preview-content th[align='center'],
.preview-content td[align='center'],
.wysiwyg-content th[align='center'],
.wysiwyg-content td[align='center'] {
  text-align: center;
}

.preview-content th[align='right'],
.preview-content td[align='right'],
.wysiwyg-content th[align='right'],
.wysiwyg-content td[align='right'] {
  text-align: right;
}

/* Editor actions styling */
.editor-actions {
  /* margin-top: 2rem; */
  padding-top: 1.5rem;
  border-top: 1px solid #e9ecef;
  display: flex;
  gap: 0.75rem;
  align-items: center;
}

.markdown-cheat-sheet {
  margin-top: 1rem;
  padding: 1rem 1.125rem;
  border: 1px solid #dbe5f0;
  border-radius: 8px;
  background: #f8fbff;
}

.markdown-cheat-sheet__title {
  margin: 0 0 0.25rem;
  font-size: 1rem;
  font-weight: 600;
  color: #1f2937;
}

.markdown-cheat-sheet__intro {
  margin: 0 0 0.875rem;
  color: #526071;
  font-size: 0.9rem;
}

.markdown-cheat-sheet__grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
  gap: 0.75rem;
}

.markdown-cheat-sheet__item {
  display: flex;
  flex-direction: column;
  gap: 0.35rem;
}

.markdown-cheat-sheet__label {
  font-size: 0.85rem;
  font-weight: 600;
  color: #334155;
}

.markdown-cheat-sheet__item code {
  display: block;
  padding: 0.55rem 0.7rem;
  border-radius: 6px;
  background: #ffffff;
  border: 1px solid #dbe5f0;
  color: #0f172a;
  font-size: 0.84rem;
  word-break: break-word;
}

.markdown-cheat-sheet__example {
  white-space: pre-wrap;
}
/* Simple resource picker styles */
.tabs { display:flex; gap:.5rem; margin-bottom: .75rem; }
/* Use global .btn styles for tab buttons */
.mode-btn { font-size: 0.8rem; }

.resource-list { max-height: 260px; overflow:auto; border:1px solid #eee; border-radius:6px; }
.resource-item { padding:.5rem .75rem; border-bottom:1px solid #f1f3f5; cursor:pointer; }
.resource-item:hover { background:#f8f9fa; }
.resource-item.selected {
  border-color: var(--primary-deep-teal);
  background: var(--extended-sky-blue);
  box-shadow: 0 2px 6px rgba(28, 107, 128, 0.15);
}
.resource-title { font-weight:600; color:#333; }
.resource-sub { font-size:.85rem; color:#666; }
.muted { color:#667085; font-weight:400; font-size:.9em; }
.link-warning {
  margin-top:.75rem;
  padding:.5rem .75rem;
  background:#fff8e1;
  border:1px solid #f59e0b;
  border-radius:6px;
  color:#4a2e00;
  font-size:.875rem;
  font-weight:500;
}
.image-grid { display:grid; grid-template-columns: repeat(auto-fill, minmax(120px, 1fr)); gap:.75rem; max-height:320px; overflow:auto; }
.image-item { border:1px solid #eee; border-radius:6px; padding:.5rem; cursor:pointer; text-align:center; }
.image-item.selected {
  border-color: var(--primary-deep-teal);
  background: var(--extended-sky-blue);
  box-shadow: 0 2px 8px rgba(28, 107, 128, 0.15);
}
.image-item img { max-width:100%; height:80px; object-fit:cover; display:block; margin:0 auto .5rem; }
.image-caption { font-size:.8rem; color:#555; word-break: break-all; }
.image-source-badge {
  display:inline-block;
  margin-top:.35rem;
  padding:.1rem .35rem;
  border-radius:999px;
  font-size:.65rem;
  text-transform:uppercase;
  letter-spacing:.3px;
  color:#475569;
  background:#f1f5f9;
}

/* Title input styling */
.title-label {
  display: block;
  margin-bottom: 1.5rem;
  font-weight: 600;
  color: #495057;
}

.title-label input {
  width: 100%;
  padding: 0.75rem;
  border: 1px solid #dee2e6;
  border-radius: 4px;
  font-size: 16px;
  line-height: 1.5;
  box-sizing: border-box;
  margin-top: 0.5rem;
  background: white;
}

.title-label input:focus {
  outline: none;
  border-color: #205493;
  box-shadow: 0 0 0 2px rgba(0, 122, 204, 0.1);
}

/* Preview label styling */
.preview-label {
  display: block;
  margin-bottom: 0.25rem;
  font-weight: normal;
}

/* Split‐pane layout */
.split-pane {
  display: flex;
  gap: 1rem;
  margin-bottom: 1rem;
}

.pane {
  flex: 1;
  display: flex;
  flex-direction: column;
}

.input-pane textarea {
  width: 100%;
  padding: 0.5rem;
  box-sizing: border-box;
}

.preview-container {
  display: flex;
  flex-direction: column;
}

.preview-pane {
  background: #f9f9f9;
  border: 1px solid #ddd;
  overflow-y: auto;
  padding: 1rem;
  flex: 1;
}

/* Rendered Markdown styles (optional) */
.preview h1,
.preview h2,
.preview h3 {
  margin-top: 1.5rem;
  margin-bottom: 0.5rem;
}
.preview p {
  line-height: 1.6;
  margin-bottom: 1rem;
}

/* Save section */
.save-section {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 0.75rem;
  margin-bottom: 2rem;
}

/* Remove local global button override; use shared .btn styles from assets/style.css */

/* Save success message */
.save-success-message {
  background: #d4edda;
  border: 1px solid #c3e6cb;
  border-radius: 4px;
  padding: 0.5rem 0.75rem;
  color: #155724;
  font-size: 0.9rem;
  animation: fadeIn 0.3s ease-in;
}

@keyframes fadeIn {
  from { opacity: 0; transform: translateY(-10px); }
  to { opacity: 1; transform: translateY(0); }
}

/* Markdown Cheatsheet */
.markdown-cheatsheet {
  background: #f8f9fa;
  border: 1px solid #e9ecef;
  border-radius: 6px;
  padding: 1.5rem;
  margin-top: 1rem;
}

.markdown-cheatsheet h3 {
  margin-top: 0;
  margin-bottom: 1rem;
  color: #495057;
  font-size: 1.1rem;
}

.cheatsheet-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(250px, 1fr));
  gap: 1rem;
}

.cheatsheet-section {
  background: white;
  padding: 1rem;
  border-radius: 4px;
  border: 1px solid #dee2e6;
}

.cheatsheet-section strong {
  display: block;
  margin-bottom: 0.5rem;
  color: #495057;
}

.cheatsheet-section pre {
  background: #f8f9fa;
  padding: 0.5rem;
  border-radius: 3px;
  font-size: 0.85rem;
  margin: 0;
  border: 1px solid #e9ecef;
}

/* Editor layout styles */
.editor-layout {
  display: flex;
  flex-direction: column;
  gap: 1rem;
}

/* Content section styles */
.content-section {
  display: flex;
  flex-direction: column;
}

.content-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 0.5rem;
}

.content-label {
  font-weight: 600;
  color: #495057;
}

.cheatsheet-link {
  color: #205493;
  text-decoration: none;
  font-size: 0.875rem;
}

.cheatsheet-link:hover {
  text-decoration: underline;
}

/* Preview section styles */
.preview-section {
  display: flex;
  flex-direction: column;
}

/* Frontmatter section styles */
.frontmatter-section {
  display: flex;
  flex-direction: column;
  margin-bottom: 2rem;
}

.frontmatter-label {
  display: block;
  margin-bottom: 0.5rem;
  font-weight: 600;
  color: #495057;
}

.frontmatter-textarea {
  width: 100%;
  min-height: 140px;
  padding: 0.75rem;
  border: 1px solid #dee2e6;
  border-radius: 4px;
  font-family: 'Courier New', monospace;
  font-size: 13px;
  line-height: 1.4;
  resize: vertical;
  box-sizing: border-box;
}

.frontmatter-textarea:focus {
  outline: none;
  border-color: #205493;
  box-shadow: 0 0 0 2px rgba(0, 122, 204, 0.1);
}

/* Responsive design for frontmatter */
@media (min-width: 768px) {
  .frontmatter-section {
    max-width: 50%;
  }
}

@media (max-width: 767px) {
  .frontmatter-section {
    width: 100%;
  }
}

/* Content toolbar styles */
.content-toolbar {
  display: flex;
  gap: 0.75rem;
  padding: 0.75rem;
  background: #f8f9fa;
  border: 1px solid #dee2e6;
  border-radius: 4px;
  margin-bottom: 0.5rem;
  align-items: center;
  flex-wrap: wrap;
}

.toolbar-group {
  display: flex;
  gap: 0.5rem;
  align-items: center;
}

.toolbar-separator {
  width: 1px;
  height: 24px;
  background: #dee2e6;
  margin: 0 0.25rem;
}

.toolbar-btn {
  padding: 0.5rem 0.75rem;
  background: white;
  color: #495057;
  border: 1px solid #dee2e6;
  border-radius: 3px;
  cursor: pointer;
  font-size: 0.875rem;
  font-weight: 500;
  transition: all 0.2s ease;
  white-space: nowrap;
}

.toolbar-btn:hover {
  background: #e9ecef;
  color: #212529;
  border-color: #adb5bd;
}

.toolbar-btn:active {
  background: #dee2e6;
  color: #000;
}

.toolbar-btn--active {
  background: #205493;
  color: #fff;
  border-color: #205493;
}
.toolbar-btn--active:hover {
  background: #1a4475;
  border-color: #1a4475;
}

.toolbar-btn.active {
  background: #205493;
  color: white;
  border-color: #205493;
}

.mode-btn {
  font-size: 0.8rem;
  padding: 0.4rem 0.6rem;
}

/* Dropdown styles */
.dropdown {
  position: relative;
  display: inline-block;
}

.dropdown-btn {
  position: relative;
  display: inline-flex;
  align-items: center;
  gap: 0.35rem;
}

.dropdown-content {
  display: none;
  position: absolute;
  top: 100%;
  left: 0;
  background: white;
  min-width: 180px;
  box-shadow: 0 4px 12px rgba(0, 0, 0, 0.15);
  border: 1px solid #dee2e6;
  border-radius: 4px;
  z-index: 100;
  margin-top: 2px;
}

.dropdown:hover .dropdown-content,
.dropdown:focus-within .dropdown-content {
  display: block;
}

.dropdown-item {
  display: block;
  width: 100%;
  padding: 0.5rem 0.75rem;
  background: none;
  border: none;
  text-align: left;
  cursor: pointer;
  font-size: 0.875rem;
  color: #495057;
  transition: background-color 0.2s ease;
}

.dropdown-item:hover {
  background: #f8f9fa;
}

.dropdown-item:first-child {
  border-radius: 4px 4px 0 0;
}

.dropdown-item:last-child {
  border-radius: 0 0 4px 4px;
}

.toolbar-dropdown__caret {
  font-size: 0.7rem;
  color: #667085;
}

/* Content textarea styles */
.content-textarea {
  width: 100%;
  min-height: 300px;
  padding: 1.25rem;
  border: 1px solid #dee2e6;
  border-radius: 4px;
  font-family: 'Courier New', monospace;
  font-size: 14px;
  line-height: 1.5;
  resize: vertical;
  box-sizing: border-box;
}

.content-textarea:focus {
  outline: none;
  border-color: #205493;
  box-shadow: 0 0 0 2px rgba(0, 122, 204, 0.1);
}

/* WYSIWYG editor styles */
.wysiwyg-textarea {
  width: 100%;
  min-height: 300px;
  padding: 1.25rem;
  border: 1px solid #dee2e6;
  border-radius: 4px;
  font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', 'Helvetica Neue', Arial, sans-serif;
  font-size: 14px;
  line-height: 1.6;
  background: white;
  overflow-y: auto;
  cursor: text;
  box-sizing: border-box;
}

.wysiwyg-textarea:focus {
  outline: none;
  border-color: #205493;
  box-shadow: 0 0 0 2px rgba(0, 122, 204, 0.1);
}

.wysiwyg-textarea h1,
.wysiwyg-textarea h2,
.wysiwyg-textarea h3,
.wysiwyg-textarea h4,
.wysiwyg-textarea h5 {
  margin-top: 1.5rem;
  margin-bottom: 0.5rem;
  font-weight: 600;
}

.wysiwyg-textarea p {
  margin-bottom: 1rem;
}

.wysiwyg-content code,
.wysiwyg-textarea code {
  background: #f8f9fa;
  padding: 0.2rem 0.4rem;
  border-radius: 3px;
  font-family: 'Courier New', monospace;
  font-size: 0.9em;
}

.wysiwyg-textarea blockquote {
  border-left: 4px solid #dee2e6;
  padding-left: 1rem;
  margin: 1rem 0;
  color: #6c757d;
}

.wysiwyg-textarea table {
  border-collapse: collapse;
  width: 100%;
  margin: 1rem 0;
}

.wysiwyg-textarea th,
.wysiwyg-textarea td {
  border: 1px solid #dee2e6;
  padding: 0.5rem;
  text-align: left;
}

.wysiwyg-textarea th {
  background: #f8f9fa;
  font-weight: 600;
}

.wysiwyg-textarea img {
  max-width: 100%;
  height: auto;
  border-radius: 4px;
  margin: 0.5rem 0;
  box-shadow: 0 2px 4px rgba(0, 0, 0, 0.1);
}

/* Modal overlay styles */
.modal-overlay {
  position: fixed;
  top: 0;
  left: 0;
  right: 0;
  bottom: 0;
  width: 100vw;
  height: 100vh;
  background: rgba(0, 0, 0, 0.6);
  display: flex;
  align-items: center;
  justify-content: center;
  z-index: 1000;
  backdrop-filter: blur(2px);
}

.modal-content {
  background: white;
  border-radius: 8px;
  max-width: 90vw;
  max-height: 85vh;
  min-width: 500px;
  overflow-y: auto;
  box-shadow: 0 10px 25px rgba(0, 0, 0, 0.3);
  position: relative;
  display: flex;
  flex-direction: column;
}

.modal-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 1rem 1.5rem;
  border-bottom: 1px solid #dee2e6;
  background: #f8f9fa;
  border-radius: 8px 8px 0 0;
}

.modal-header h3 {
  margin: 0;
  color: #495057;
}

.close-btn {
  background: none;
  border: none;
  font-size: 1.5rem;
  cursor: pointer;
  color: #6c757d;
  padding: 0;
  width: 30px;
  height: 30px;
  display: flex;
  align-items: center;
  justify-content: center;
  border-radius: 50%;
  transition: all 0.2s ease;
}

.close-btn:hover {
  color: #495057;
  background: rgba(0, 0, 0, 0.1);
}

.modal-body {
  padding: 1.5rem;
  overflow-y: auto;
  flex: 1;
}

/* Image modal styles */
.image-mode-tabs {
  display: flex;
  gap: 0.5rem;
  margin-bottom: 1rem;
}

.tab-btn {
  padding: 0.5rem 1rem;
  background: #f8f9fa;
  color: #495057;
  border: 1px solid #dee2e6;
  border-radius: 4px;
  cursor: pointer;
  font-size: 0.875rem;
  font-weight: 500;
  transition: all 0.2s ease;
}

.tab-btn:hover {
  background: #e9ecef;
  color: #212529;
}

.tab-btn.active {
  background: #205493;
  color: white;
  border-color: #205493;
  font-weight: 600;
}

.image-upload, .image-url-input-container, .existing-images {
  margin-top: 1rem;
}

.file-input {
  width: 100%;
  padding: 0.5rem;
  border: 1px solid #dee2e6;
  border-radius: 4px;
  margin-bottom: 0.5rem;
}

.file-preview {
  margin-top: 1rem;
  padding: 1rem;
  background: #f8f9fa;
  border: 1px solid #dee2e6;
  border-radius: 4px;
}

.selected-file {
  margin-bottom: 1rem;
  font-weight: 500;
  color: #495057;
}

.help-text {
  margin: 0;
  color: #6c757d;
  font-size: 0.875rem;
}

.image-url-input {
  width: 100%;
  padding: 0.5rem;
  border: 1px solid #dee2e6;
  border-radius: 4px;
  margin-bottom: 0.5rem;
}

.images-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(150px, 1fr));
  gap: 1rem;
}

.image-item {
  border: 1px solid #dee2e6;
  border-radius: 4px;
  padding: 0.5rem;
  cursor: pointer;
  transition: all 0.2s ease;
}

.image-item:hover {
  border-color: #205493;
  background: #f8f9fa;
}

.image-item img {
  width: 100%;
  height: 100px;
  object-fit: cover;
  border-radius: 3px;
}

.image-item .image-name {
  margin-top: 0.5rem;
  font-size: 0.875rem;
  text-align: center;
  word-break: break-word;
}

.no-images {
  text-align: center;
  color: #6c757d;
  padding: 2rem;
}

/* Link modal styles */
.link-mode-tabs {
  display: flex;
  gap: 0.5rem;
  margin-bottom: 1rem;
}

.manual-section,
.existing-links {
  margin-top: 1.5rem;
}

.link-input {
  width: 100%;
  padding: 0.5rem;
  border: 1px solid #dee2e6;
  border-radius: 4px;
  margin-bottom: 0.5rem;
}

.link-url-input {
  width: 100%;
  padding: 0.5rem;
  border: 1px solid #dee2e6;
  border-radius: 4px;
  margin-bottom: 0.5rem;
}

.links-list {
  max-height: 300px;
  overflow-y: auto;
}

.link-item {
  border: 1px solid #dee2e6;
  border-radius: 4px;
  padding: 1rem;
  margin-bottom: 0.5rem;
  cursor: pointer;
  transition: all 0.2s ease;
  background: white;
}

.link-item:hover {
  border-color: #205493;
  background: #f8f9fa;
  box-shadow: 0 2px 4px rgba(0, 0, 0, 0.05);
}

.link-title {
  font-weight: bold;
  margin-bottom: 0.25rem;
  color: #495057;
}

.link-url {
  color: #205493;
  font-size: 0.875rem;
  margin-bottom: 0.25rem;
  word-break: break-all;
}

.link-type {
  font-size: 0.75rem;
  color: #6c757d;
  text-transform: uppercase;
  display: inline-block;
}

.no-links {
  text-align: center;
  color: #6c757d;
  padding: 2rem;
}

/* Button styles */
.btn-primary {
  margin-right: 0.5rem;
  margin-bottom: 0.5rem;
}

.btn-primary:disabled {
  opacity: 0.6;
  cursor: not-allowed;
}

/* Table modal styles */
.table-creator {
  max-width: 600px;
}

.table-size-controls {
  margin-bottom: 1.5rem;
}

.table-size-controls label {
  display: block;
  margin-bottom: 0.5rem;
  font-weight: 600;
  color: #495057;
}

.size-slider {
  width: 100%;
  margin-bottom: 1rem;
}

.table-preview {
  margin-bottom: 1.5rem;
}

.table-preview h4 {
  margin-bottom: 0.75rem;
  color: #495057;
}

.table-grid {
  border: 1px solid #dee2e6;
  border-radius: 4px;
  overflow: hidden;
  background: white;
}

.table-row {
  display: flex;
}

.table-cell {
  flex: 1;
  padding: 0.5rem;
  border-right: 1px solid #dee2e6;
  border-bottom: 1px solid #dee2e6;
  font-size: 0.875rem;
  min-height: 40px;
  display: flex;
  align-items: center;
}

.table-cell:last-child {
  border-right: none;
}

.table-row:last-child .table-cell {
  border-bottom: none;
}

.table-cell.header {
  background: #f8f9fa;
  font-weight: 600;
  color: #495057;
}

.table-actions {
  display: flex;
  gap: 0.75rem;
  justify-content: flex-end;
}

.btn-secondary {
  margin-left: 0.5rem;
}

.object-id-badge {
  display: inline-block;
  font-size: 0.75rem;
  font-weight: 500;
  color: #5a6a8a;
  background: #e8eef7;
  border: 1px solid #c5d3f0;
  border-radius: 10px;
  padding: 0.1rem 0.5rem;
  margin-left: 0.5rem;
  vertical-align: middle;
  letter-spacing: 0.01em;
}

/* Active Snippets Bar */
.active-snippets-bar {
  margin: 0.5rem 0 0.25rem;
  padding: 0.5rem 0.75rem;
  background: #f8f9ff;
  border: 1px solid #d0d9f0;
  border-radius: 6px;
  font-size: 0.85rem;
}
.active-snippets-label {
  font-weight: 600;
  color: #205493;
  margin-bottom: 0.35rem;
}
.active-snippets-list {
  display: flex;
  flex-wrap: wrap;
  gap: 0.4rem;
}
.active-snippet-item {
  display: flex;
  align-items: center;
  gap: 0.3rem;
  background: #fff;
  border: 1px solid #c5d3f0;
  border-radius: 20px;
  padding: 0.15rem 0.5rem 0.15rem 0.65rem;
}
.active-snippet-title {
  color: #212529;
  font-size: 0.82rem;
}
.snip-action-btn {
  background: none;
  border: none;
  cursor: pointer;
  font-size: 0.75rem;
  padding: 0.1rem 0.25rem;
  border-radius: 3px;
  line-height: 1;
}
.snip-edit-btn { color: #205493; }
.snip-edit-btn:hover { background: #e8eef7; }
.snip-remove-btn { color: #dc3545; }
.snip-remove-btn:hover { background: #fde8ea; }

/* Snippet modals */
.modal-overlay {
  position: fixed;
  inset: 0;
  background: rgba(0,0,0,0.45);
  display: flex;
  align-items: center;
  justify-content: center;
  z-index: 2000;
}
.snippet-modal, .variable-modal {
  background: #fff;
  border-radius: 8px;
  width: 540px;
  max-width: 95vw;
  box-shadow: 0 8px 32px rgba(0,0,0,0.18);
  display: flex;
  flex-direction: column;
}
.variable-modal { width: 500px; max-width: 95vw; background: #fff; border-radius: 8px; }
.variable-modal form { margin: 0; }
.variable-token-preview { font-size: .8rem; color: #64748b; }
.variable-default-value { resize: vertical; background: #f8fafc; }
.modal-help { margin: 0 0 1rem; color: #64748b; font-size: .9rem; }
.variable-modal .error-banner { padding: .6rem .75rem; color: #b91c1c; background: #fef2f2; border: 1px solid #fecaca; border-radius: 6px; }
.modal-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 1rem 1.25rem 0.75rem;
  border-bottom: 1px solid #e9ecef;
}
.modal-header h3 { margin: 0; font-size: 1.05rem; }
.close-btn {
  background: none;
  border: none;
  font-size: 1.4rem;
  cursor: pointer;
  color: #6c757d;
  line-height: 1;
  padding: 0;
}
.close-btn:hover { color: #333; }
.modal-body {
  padding: 1rem 1.25rem;
}
.modal-footer {
  display: flex;
  align-items: center;
  padding: 0.75rem 1.25rem 1rem;
  border-top: 1px solid #e9ecef;
  gap: 0.5rem;
}
.form-label {
  display: block;
  font-size: 0.85rem;
  font-weight: 500;
  color: #495057;
  margin-bottom: 0.35rem;
}
.required { color: #dc3545; }
.snippet-content-area {
  font-family: 'Courier New', Courier, monospace;
  font-size: 0.85rem;
  resize: vertical;
}
.snippet-create-editor {
  min-height: 260px;
}

.snippet-create-editor :deep(.rte-wysiwyg-editor) {
  min-height: 260px;
}

.snippet-create-editor :deep(.wysiwyg-content) {
  min-height: 200px;
}
</style>
