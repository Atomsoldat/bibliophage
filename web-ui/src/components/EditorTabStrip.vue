<script setup lang="ts">
import { Icon } from '@iconify/vue'
import { useEditorTabStore } from '../stores/editorTabs'

const emit = defineEmits<{
  /** Ask the parent to close this tab. The parent decides whether to confirm (dirty) first. */
  requestClose: [tabId: string]
}>()

const store = useEditorTabStore()

function activate(tabId: string) {
  store.setActiveTab(tabId)
}

function requestClose(tabId: string) {
  emit('requestClose', tabId)
}
</script>

<template>
  <div
    v-if="store.tabs.length > 0"
    role="tablist"
    class="editor-tab-strip flex flex-nowrap overflow-x-auto bg-base-200"
  >
    <div
      v-for="tab in store.tabs"
      v-bind:key="tab.id"
      data-testid="editor-tab"
      role="tab"
      class="editor-tab group flex items-center gap-2 px-3 py-2 cursor-pointer select-none border-r border-base-300 whitespace-nowrap text-sm transition-colors"
      v-bind:class="tab.id === store.activeTabId ? 'tab-active' : 'inactive'"
      v-bind:aria-selected="tab.id === store.activeTabId"
      v-bind:title="tab.title"
      @click="activate(tab.id)"
    >
      <Icon icon="heroicons:document-text" class="shrink-0 opacity-60" />
      <span class="truncate max-w-[14rem]">{{ tab.title }}</span>

      <!-- Fixed-size trailing slot: dot and × occupy the SAME box, so the tab
           width never changes on hover — only which glyph is visible. -->
      <span class="tab-indicator relative shrink-0 inline-flex items-center justify-center">
        <!-- Dirty dot (hidden on hover, where the close button takes over) -->
        <span
          v-if="tab.isDirty"
          data-testid="editor-tab-dirty"
          class="dirty-dot text-warning group-hover:opacity-0"
          title="Unsaved changes"
        >●</span>

        <!-- Close button (overlaid; shown on hover, or always when clean) -->
        <button
          type="button"
          data-testid="editor-tab-close"
          v-bind:data-tab-id="tab.id"
          class="close-btn absolute inset-0 inline-flex items-center justify-center rounded opacity-0 hover:bg-base-300 group-hover:opacity-100"
          v-bind:class="{ 'opacity-100': !tab.isDirty }"
          title="Close tab"
          @click.stop="requestClose(tab.id)"
        >
          <Icon icon="heroicons:x-mark" />
        </button>
      </span>
    </div>
  </div>
</template>

<style scoped>
.editor-tab.inactive {
  background-color: oklch(var(--b2));
  color: oklch(var(--bc) / 0.65);
}

.editor-tab.inactive:hover {
  background-color: oklch(var(--b3));
  color: oklch(var(--bc) / 0.9);
}

.editor-tab.tab-active {
  /* Match the editor surface below so the active tab reads as "attached". */
  background-color: oklch(var(--b1));
  color: oklch(var(--bc));
  box-shadow: inset 0 2px 0 oklch(var(--p));
}

/* Fixed trailing slot so the tab never resizes when the dot ↔ × swap. */
.tab-indicator {
  width: 1.25rem;
  height: 1.25rem;
}

/* Thin, unobtrusive scrollbar for tab overflow. */
.editor-tab-strip {
  scrollbar-width: thin;
}
.editor-tab-strip::-webkit-scrollbar {
  height: 4px;
}
.editor-tab-strip::-webkit-scrollbar-thumb {
  background-color: oklch(var(--bc) / 0.2);
  border-radius: 2px;
}
</style>
