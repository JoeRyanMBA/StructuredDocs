<template>
  <div class="topic-wrapper" :data-topic-id="topic.id">
    <div
      class="collection-topic-item"
      :class="{
        'selected': organizeView.selectedTopics.has(topic.id),
        'active-topic': String(organizeView.activeTopicId) === String(topic.id),
        'drop-target': organizeView.dropTarget === topic.id
      }"
      @click="handleClick"
      @contextmenu="handleRightClick"
    >
      <div class="collection-topic-item-row" style="display: flex; align-items: center; width: 100%;" :tabindex="organizeView.organizeMode ? -1 : 0" :aria-current="String(organizeView.activeTopicId) === String(topic.id) ? 'page' : undefined" @keydown.enter.prevent="organizeView.previewTopic(topic)" @keydown.space.prevent="organizeView.previewTopic(topic)">
        <div v-if="topic.children && topic.children.length > 0" class="expand-toggle" @click.stop="organizeView.toggleExpansion(topic.id)">
          <svg width="12" height="12" viewBox="0 0 12 12" fill="none">
            <path v-if="organizeView.expandedTopics.has(topic.id)" d="M3 4.5L6 7.5L9 4.5" :stroke="organizeView.arrowColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/>
            <path v-else d="M4.5 3L7.5 6L4.5 9" :stroke="organizeView.arrowColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/>
          </svg>
        </div>
        <div v-else class="expand-spacer"></div>
        <input
          v-if="organizeView.organizeMode"
          type="checkbox"
          class="topic-select-checkbox"
          :checked="organizeView.selectedTopics.has(topic.id)"
          :aria-label="`Select ${topic.title}`"
          @click.stop
          @change="organizeView.handleTopicSelectionToggle(topic, $event)"
        >
        <div v-if="organizeView.organizeMode" class="drag-handle">
          <svg width="12" height="12" viewBox="0 0 12 12" fill="none">
            <circle cx="2" cy="2" r="1" fill="#999"/>
            <circle cx="6" cy="2" r="1" fill="#999"/>
            <circle cx="10" cy="2" r="1" fill="#999"/>
            <circle cx="2" cy="6" r="1" fill="#999"/>
            <circle cx="6" cy="6" r="1" fill="#999"/>
            <circle cx="10" cy="6" r="1" fill="#999"/>
            <circle cx="2" cy="10" r="1" fill="#999"/>
            <circle cx="6" cy="10" r="1" fill="#999"/>
            <circle cx="10" cy="10" r="1" fill="#999"/>
          </svg>
        </div>
        <div class="topic-content-row" style="display: flex; align-items: center; flex: 1; min-width: 0;">
          <span class="topic-id-badge">#{{ topic.id }}</span>
          <span class="topic-title">{{ topic.title }}</span>
          <span :class="['topic-status-badge', 'status-' + (topic.status || 'draft')]">{{ topic.status || 'draft' }}</span>
          <span v-if="topic.children && topic.children.length > 0" class="child-count">
            ({{ topic.children.length }})
          </span>
          <div class="topic-actions" style="margin-left: auto;">
            <button class="icon-btn" @click.stop="organizeView.previewTopic(topic)" title="Preview this topic" aria-label="Preview topic">
              <i class="bi bi-zoom-in" aria-hidden="true"></i>
            </button>
            <button v-if="organizeView.organizeMode" class="topic-btn up" title="Move up" aria-label="Move up" @click.stop="organizeView.moveTopicUp(topic)">▲</button>
            <button v-if="organizeView.organizeMode" class="topic-btn down" title="Move down" aria-label="Move down" @click.stop="organizeView.moveTopicDown(topic)">▼</button>
            <!-- Hide indent button at max depth (H5 = depth 4) -->
            <button v-if="organizeView.organizeMode && depth < 4" class="topic-btn right" title="Indent" aria-label="Indent" @click.stop="organizeView.indentTopic(topic)">▶</button>
            <button v-if="organizeView.organizeMode" class="topic-btn left" title="Outdent" aria-label="Outdent" @click.stop="organizeView.outdentTopic(topic)">◀</button>
          </div>
        </div>
      </div>
    </div>

    <!-- Recursively render children when expanded (supports up to H5 = depth 4) -->
    <div
      v-if="topic.children && topic.children.length > 0 && organizeView.expandedTopics.has(topic.id)"
      class="child-topics"
    >
      <draggable
        :list="topic.children"
        :disabled="!organizeView.organizeMode"
        group="topics"
        item-key="id"
        @change="organizeView.onTopicDrop"
        class="child-topics-list"
        :fallback-tolerance="5"
        :force-fallback="true"
        handle=".drag-handle"
      >
        <template #item="{ element: childTopic }">
          <OrganizeTopicNode :topic="childTopic" :depth="depth + 1" />
        </template>
      </draggable>
    </div>
  </div>
</template>

<script>
import draggable from 'vuedraggable'

export default {
  name: 'OrganizeTopicNode',
  components: { draggable },
  inject: ['organizeView'],
  props: {
    topic: {
      type: Object,
      required: true
    },
    depth: {
      type: Number,
      default: 0
    },
    topicIndex: {
      type: Number,
      default: -1
    }
  },
  methods: {
    handleClick(event) {
      event.preventDefault()
      event.stopPropagation()
      if (!this.organizeView.organizeMode) {
        this.organizeView.previewTopic(this.topic)
        return
      }
      if (event.shiftKey && this.organizeView.lastSelectedTopicId !== null) {
        this.organizeView.selectTopicRange(this.organizeView.lastSelectedTopicId, this.topic.id)
      } else if (event.ctrlKey || event.metaKey) {
        this.organizeView.toggleTopicSelection(this.topic.id)
      } else {
        this.organizeView.clearSelection()
        this.organizeView.selectTopic(this.topic.id)
      }
      this.organizeView.lastSelectedTopicId = this.topic.id
    },
    handleRightClick(event) {
      if (!this.organizeView.organizeMode) return
      this.organizeView.handleTopicRightClick(this.topic, this.topicIndex, event)
    }
  }
}
</script>

<style>
.topic-wrapper {
  display: block;
  user-select: none;
}

.collection-topic-item {
  background-color: white;
  border: 1px solid var(--extended-lavender-gray);
  padding: 0.5rem;
  margin-bottom: 0.5rem;
  border-radius: 4px;
  display: flex;
  align-items: center;
  cursor: pointer;
  user-select: none;
}

.collection-topic-item.selected {
  background-color: var(--extended-sky-blue);
  border-color: var(--primary-deep-teal);
}

.collection-topic-item.drop-target {
  background-color: var(--extended-cool-mint);
}

.collection-topic-item-row {
  display: flex;
  align-items: center;
  width: 100%;
}

.expand-toggle {
  cursor: pointer;
  margin-right: 0.25rem;
  flex-shrink: 0;
}

.expand-toggle svg path {
  stroke: var(--primary-deep-teal);
}

.expand-spacer {
  width: 12px;
  margin-right: 0.25rem;
  flex-shrink: 0;
}

.drag-handle {
  cursor: grab;
  margin-right: 0.5rem;
  flex-shrink: 0;
  user-select: none;
}

.topic-select-checkbox {
  width: 1rem;
  height: 1rem;
  margin-right: 0.5rem;
  accent-color: var(--primary-deep-teal);
  cursor: pointer;
  flex-shrink: 0;
}

.topic-content-row {
  display: flex;
  align-items: center;
  flex: 1;
  min-width: 0;
}

.topic-id-badge {
  font-size: 0.7rem;
  font-family: monospace;
  color: var(--text-secondary-cool-gray);
  background: var(--bg-light-mist-gray);
  border-radius: 3px;
  padding: 0.1rem 0.3rem;
  margin-right: 0.35rem;
  flex-shrink: 0;
  white-space: nowrap;
}

.topic-title {
  flex-grow: 1;
}

.topic-status-badge {
  font-size: 0.65rem;
  border-radius: 3px;
  padding: 0.1rem 0.3rem;
  margin-left: 0.25rem;
  flex-shrink: 0;
  white-space: nowrap;
  text-transform: uppercase;
  letter-spacing: 0.02em;
}

.child-count {
  color: var(--text-secondary-cool-gray);
  margin-left: 0.5rem;
  flex-shrink: 0;
}

.topic-actions {
  margin-left: auto;
  flex-shrink: 0;
}

.topic-actions button {
  background: none;
  border: none;
  cursor: pointer;
  padding: 0.25rem;
}

.topic-btn {
  color: var(--primary-deep-teal);
}

.icon-btn {
  background: #ffffff;
  color: var(--primary-deep-teal, #205493);
  border: 1px solid var(--border-light-gray);
  width: 32px;
  height: 32px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  border-radius: 6px;
}

.icon-btn:hover {
  background: var(--extended-seafoam-green);
  border-color: var(--extended-seafoam-green);
  color: var(--primary-medium-teal, #2b9cd8);
}

.icon-btn i {
  font-size: 16px;
  line-height: 1;
}

.child-topics {
  margin-left: 2rem;
  padding-left: 1rem;
  border-left: 2px solid var(--extended-lavender-gray);
}

.child-topics-list {
  min-height: 10px;
}
</style>
