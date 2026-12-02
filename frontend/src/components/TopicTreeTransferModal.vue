<template>
  <div class="modal-overlay" @click.self="close">
    <section class="transfer-modal" role="dialog" aria-modal="true" aria-labelledby="transfer-title">
      <div class="modal-header-row modal-header">
        <div>
          <h2 id="transfer-title">Copy or Move Topic Tree</h2>
          <p>Transfer “{{ rootTopic.title }}” and all {{ descendantCount }} subtopic{{ descendantCount === 1 ? '' : 's' }} together.</p>
        </div>
        <button class="plain-close btn-close" :disabled="saving" aria-label="Close" @click="close"></button>
      </div>

      <div class="modal-body">
        <div class="operation-options">
          <label :class="{ selected: operation === 'copy' }">
            <input v-model="operation" type="radio" value="copy" />
            <span>
              <strong>Copy</strong>
              Keep the topic tree in {{ sourceCollection.name }}.
            </span>
          </label>
          <label :class="{ selected: operation === 'move' }">
            <input v-model="operation" type="radio" value="move" />
            <span>
              <strong>Move</strong>
              Remove the topic tree from {{ sourceCollection.name }}.
            </span>
          </label>
        </div>

        <div class="destination-field">
          <label for="transfer-destination">Destination</label>
          <select id="transfer-destination" v-model="destinationMode">
            <option value="existing">Existing collection</option>
            <option value="new">Create a new collection</option>
          </select>
        </div>

        <div v-if="destinationMode === 'existing'" class="destination-field">
          <label for="transfer-collection">Collection</label>
          <select id="transfer-collection" v-model="destinationCollectionId">
            <option value="">Choose a collection…</option>
            <option v-for="collection in destinationCollections" :key="collection.id" :value="collection.id">
              {{ collection.name }}
            </option>
          </select>
          <small>The tree will be appended at the top level of the destination collection.</small>
        </div>

        <template v-else>
          <div class="destination-field">
            <label for="new-collection-name">New collection name</label>
            <input id="new-collection-name" v-model.trim="newCollection.name" type="text" maxlength="255" />
          </div>
          <div class="destination-field">
            <label for="new-collection-description">Subtitle or description</label>
            <textarea id="new-collection-description" v-model="newCollection.description" rows="3"></textarea>
          </div>
          <div class="destination-field">
            <label for="new-collection-project">Project</label>
            <select id="new-collection-project" v-model="newCollection.project_id">
              <option value="">No project</option>
              <option v-for="project in projects" :key="project.id" :value="project.id">{{ project.name }}</option>
            </select>
          </div>
        </template>

        <div class="transfer-summary">
          <strong>{{ operation === 'move' ? 'Move' : 'Copy' }} {{ topicCount }} topic{{ topicCount === 1 ? '' : 's' }}</strong>
          <ul>
            <li>Topic order and hierarchy are preserved.</li>
            <li v-if="operation === 'copy'">The source collection is unchanged.</li>
            <li v-else>The complete tree is removed from the source collection.</li>
          </ul>
        </div>

        <p v-if="error" class="transfer-error" role="alert">{{ error }}</p>
      </div>

      <div class="modal-footer">
        <button class="btn btn-secondary" :disabled="saving" @click="close">Cancel</button>
        <button class="btn btn-primary" :disabled="saving || !isValid" @click="submit">
          {{ saving ? 'Transferring…' : `${operation === 'move' ? 'Move' : 'Copy'} Topic Tree` }}
        </button>
      </div>
    </section>
  </div>
</template>

<script>
import { transferTopicTree } from '@/api/collections.js'

export default {
  name: 'TopicTreeTransferModal',
  props: {
    sourceCollection: { type: Object, required: true },
    rootTopic: { type: Object, required: true },
    collections: { type: Array, required: true },
    projects: { type: Array, default: () => [] },
  },
  emits: ['close', 'transferred'],
  data() {
    return {
      operation: 'copy',
      destinationMode: 'existing',
      destinationCollectionId: '',
      newCollection: {
        name: this.rootTopic.title,
        description: '',
        project_id: this.sourceCollection.projectId || '',
      },
      saving: false,
      error: '',
    }
  },
  computed: {
    destinationCollections() {
      const flattened = []
      const visit = collections => {
        collections.forEach(collection => {
          if (Number(collection.id) !== Number(this.sourceCollection.id)) flattened.push(collection)
          visit(collection.children || [])
        })
      }
      visit(this.collections)
      return flattened
    },
    topicCount() {
      const count = node => 1 + (node.children || []).reduce((total, child) => total + count(child), 0)
      return count(this.rootTopic)
    },
    descendantCount() {
      return this.topicCount - 1
    },
    isValid() {
      return this.destinationMode === 'existing'
        ? Boolean(this.destinationCollectionId)
        : Boolean(this.newCollection.name)
    },
  },
  methods: {
    close() {
      if (!this.saving) this.$emit('close')
    },
    async submit() {
      if (this.saving || !this.isValid) return
      this.saving = true
      this.error = ''
      const payload = {
        source_collection_id: this.sourceCollection.id,
        root_topic_id: this.rootTopic.id,
        operation: this.operation,
      }
      if (this.destinationMode === 'existing') {
        payload.destination_collection_id = Number(this.destinationCollectionId)
      } else {
        payload.new_collection = {
          ...this.newCollection,
          project_id: this.newCollection.project_id ? Number(this.newCollection.project_id) : null,
        }
      }
      try {
        const result = await transferTopicTree(payload)
        this.$emit('transferred', result)
      } catch (error) {
        this.error = error?.response?.data?.error || error?.message || 'The topic tree could not be transferred.'
      } finally {
        this.saving = false
      }
    },
  },
}
</script>

<style scoped>
.modal-overlay {
  position: fixed;
  inset: 0;
  z-index: 1100;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 1rem;
  background: rgba(0, 0, 0, .45);
}

.transfer-modal {
  width: min(620px, 100%);
  max-height: 90vh;
  overflow: auto;
  background: var(--bg-white, #fff);
  border-radius: 8px;
  box-shadow: 0 12px 40px rgba(0, 0, 0, .22);
}

.modal-header {
  justify-content: space-between;
  padding: 1rem 1.25rem;
  border-bottom: 1px solid var(--extended-lavender-gray, #ddd);
}

.modal-header h2 { margin: 0; font-size: 1.35rem; }
.modal-header p { margin: .35rem 0 0; color: var(--text-secondary-cool-gray, #687078); }
.modal-body { padding: 1.25rem; }
.operation-options { display: grid; grid-template-columns: 1fr 1fr; gap: .75rem; }
.operation-options label {
  display: flex;
  gap: .6rem;
  padding: .85rem;
  border: 1px solid var(--extended-lavender-gray, #ddd);
  border-radius: 6px;
  cursor: pointer;
}
.operation-options label.selected { border-color: var(--primary-deep-teal, #005b6e); background: var(--extended-cool-mint, #eaf6f6); }
.operation-options span { display: flex; flex-direction: column; gap: .2rem; font-size: .9rem; }
.destination-field { display: flex; flex-direction: column; gap: .35rem; margin-top: 1rem; }
.destination-field label { font-weight: 600; }
.destination-field input, .destination-field select, .destination-field textarea {
  width: 100%;
  padding: .55rem .65rem;
  border: 1px solid var(--extended-lavender-gray, #ced4da);
  border-radius: 5px;
}
.destination-field small { color: var(--text-secondary-cool-gray, #687078); }
.transfer-summary { margin-top: 1.25rem; padding: .85rem; background: var(--bg-light-mist-gray, #f7f9fa); border-radius: 6px; }
.transfer-summary ul { margin: .4rem 0 0; padding-left: 1.2rem; }
.transfer-error { margin: 1rem 0 0; color: #b42318; }
.modal-footer { display: flex; justify-content: flex-end; gap: .5rem; padding: 1rem 1.25rem; border-top: 1px solid var(--extended-lavender-gray, #ddd); }

@media (max-width: 560px) {
  .operation-options { grid-template-columns: 1fr; }
}
</style>
