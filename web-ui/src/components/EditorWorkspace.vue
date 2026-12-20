<script setup lang="ts">
import type { DocumentListItem } from '../bibliophage/v1alpha3/document_pb'
import type { Tag } from '../bibliophage/v1alpha3/tag_pb'
import { Icon } from '@iconify/vue'
import { storeToRefs } from 'pinia'
import { computed, onMounted, ref } from 'vue'
import { useBulkDelete } from '../composables/useBulkDelete'
import { useBulkMetadataEdit } from '../composables/useBulkMetadataEdit'
import { useDocumentApi } from '../composables/useDocumentApi'
import { useLogger } from '../composables/useLogger'
import { useDocumentStore } from '../stores/documents'
import { useEditorTabStore } from '../stores/editorTabs'
import { SortOrder } from '../utils/protoHelpers'
import ChunkEditorModal from './ChunkEditorModal.vue'
import DocumentDeleteButton from './DocumentDeleteButton.vue'
import DocumentEditMetadataButton from './DocumentEditMetadataButton.vue'
import DocumentNewEntryButton from './DocumentNewEntryButton.vue'
import DocumentTable from './DocumentTable.vue'
import EditorTabStrip from './EditorTabStrip.vue'
import TextEditorCard from './TextEditorCard.vue'

const store = useEditorTabStore()
const documentStore = useDocumentStore()
const { documents, loading, selectedIds } = storeToRefs(documentStore)
const api = useDocumentApi()
const logger = useLogger()

const nameQuery = ref('')
const pageSize = ref(20)
const pageNumber = ref(0)

// Bulk actions (composables handle modal state and logic).
const bulkMetadataEdit = useBulkMetadataEdit()
const bulkDelete = useBulkDelete()

// Embed / chunk modal state.
const showEmbedModal = ref(false)
const embedDocumentId = ref<string | null>(null)

function handleEmbedDocument(target: DocumentListItem) {
  embedDocumentId.value = target.id
  showEmbedModal.value = true
}

function closeEmbedModal() {
  showEmbedModal.value = false
  embedDocumentId.value = null
}

// The tab currently shown in the editor pane.
const activeTab = computed(() =>
  store.activeTabId ? store.getTab(store.activeTabId) : undefined,
)

// Proto message classes carry methods that Vue's reactive unwrapping strips,
// so bindings need the proto type re-asserted to satisfy child prop types.
const documentList = computed(() => documents.value as unknown as DocumentListItem[])
const activeTabTags = computed(() => (activeTab.value?.tags ?? []) as unknown as Tag[])

// Close-confirmation dialog state.
const pendingCloseTabId = ref<string | null>(null)
const showCloseConfirm = computed(() => pendingCloseTabId.value !== null)

onMounted(async () => {
  try {
    await api.initialise()
    await handleSearchSubmit()
  }
  catch (error) {
    logger.error(`Failed to initialise workspace: ${(error as Error).message}`)
  }
})

async function handleSearchSubmit() {
  await documentStore.search({
    nameQuery: nameQuery.value,
    pageSize: pageSize.value,
    pageNumber: pageNumber.value,
    sortOrder: SortOrder.NAME_ASC,
  })
}

// Picker → open (or focus) a tab for the chosen document.
async function handlePickDocument(target: DocumentListItem) {
  try {
    await api.initialise()
    const response = await api.getDocument(target.id)
    if (!response.success || !response.document) {
      logger.error(`Failed to fetch document: ${response.message}`)
      return
    }
    store.openOrFocusTab({
      title: response.document.name,
      content: response.document.content || '',
      documentId: response.document.id,
      isNew: false,
      tags: response.document.tags,
    })
  }
  catch (error) {
    logger.error(`Error fetching document: ${(error as Error).message}`)
  }
}

// Per-field update from the editor card, routed into the active tab.
function updateActiveTab(field: 'title' | 'content' | 'documentId', value: string): void
function updateActiveTab(field: 'isNew', value: boolean): void
function updateActiveTab(field: 'title' | 'content' | 'documentId' | 'isNew', value: string | boolean) {
  if (store.activeTabId)
    store.updateDocument(store.activeTabId, { [field]: value })
}

async function handleSave() {
  const tab = activeTab.value
  if (!tab) {
    logger.error('No active tab to save')
    return
  }
  try {
    if (tab.isNew) {
      const response = await api.storeDocument({
        name: tab.title,
        content: tab.content,
        tags: [],
      })
      if (response?.success && response.document) {
        store.updateDocument(tab.id, {
          documentId: response.document.id,
          isNew: false,
        })
        store.markSaved(tab.id)
        logger.success(`Document created: ${response.document.id}`)
        await documentStore.reload()
      }
      else {
        logger.error(`Failed to create document: ${response?.message || 'Unknown error'}`)
      }
    }
    else {
      const response = await api.updateDocument({
        id: tab.documentId,
        name: tab.title,
        content: tab.content,
      })
      if (response?.success) {
        store.markSaved(tab.id)
        logger.success('Document updated')
        await documentStore.reload()
      }
      else {
        logger.error(`Failed to update document: ${response?.message || 'Unknown error'}`)
      }
    }
  }
  catch (error) {
    logger.error(`Error while saving document: ${(error as Error).message}`)
  }
}

// Close request from the tab strip: confirm first if the tab is dirty.
function handleRequestClose(tabId: string) {
  const tab = store.getTab(tabId)
  if (!tab)
    return
  if (tab.isDirty) {
    pendingCloseTabId.value = tabId
  }
  else {
    store.closeTab(tabId)
  }
}

function confirmClose() {
  if (pendingCloseTabId.value) {
    store.closeTab(pendingCloseTabId.value)
    pendingCloseTabId.value = null
  }
}

function cancelClose() {
  pendingCloseTabId.value = null
}
</script>

<template>
  <div class="editor-workspace flex h-full">
    <!-- Picker pane -->
    <section
      data-testid="workspace-picker"
      class="workspace-picker flex flex-col gap-3 p-4 overflow-y-auto border-r border-base-300 bg-base-200/40"
    >
      <div class="flex items-center justify-between gap-2">
        <h2 class="text-lg font-bold">
          Documents
        </h2>
        <DocumentNewEntryButton />
      </div>

      <!-- Inline search (slim, fits the sidebar) -->
      <form class="join w-full" @submit.prevent="handleSearchSubmit">
        <input
          v-model="nameQuery"
          type="text"
          placeholder="Search documents…"
          class="input input-bordered input-sm join-item w-full min-w-0"
        >
        <button
          type="submit"
          class="btn btn-accent btn-sm join-item"
          v-bind:disabled="loading"
          title="Search"
        >
          <Icon v-if="!loading" icon="game-icons:magnifying-glass" />
          <span v-else class="loading loading-spinner loading-xs" />
        </button>
      </form>

      <!-- Bulk actions (shown when documents are selected) -->
      <div
        v-if="selectedIds.size > 0"
        class="flex items-center justify-between gap-2 rounded-lg bg-base-300/60 px-3 py-2"
      >
        <span class="text-sm">{{ selectedIds.size }} selected</span>
        <div class="flex gap-1">
          <DocumentEditMetadataButton v-bind:bulk-edit="bulkMetadataEdit" />
          <DocumentDeleteButton v-bind:bulk-delete="bulkDelete" />
          <button
            type="button"
            class="btn btn-xs btn-ghost btn-circle"
            title="Clear selection"
            @click="selectedIds.clear()"
          >
            <Icon icon="heroicons:x-mark" />
          </button>
        </div>
      </div>

      <!-- Document list / empty state -->
      <div class="flex-1 min-h-0">
        <div
          v-if="!loading && documentList.length === 0"
          class="flex flex-col items-center justify-center gap-2 py-10 text-center text-base-content/50"
        >
          <Icon icon="heroicons:document" class="text-4xl opacity-60" />
          <p class="font-medium">
            No documents found
          </p>
          <p class="text-xs">
            Upload a PDF or create a new entry to get started
          </p>
        </div>
        <DocumentTable
          v-else
          v-model="selectedIds"
          v-bind:data="documentList"
          v-bind:loading="loading"
          @edit="handlePickDocument"
          @embed="handleEmbedDocument"
        />
      </div>
    </section>

    <!-- Editor pane -->
    <section
      v-if="activeTab"
      data-testid="workspace-editor"
      class="workspace-editor flex-1 flex flex-col min-w-0 p-4 gap-0"
    >
      <EditorTabStrip
        class="rounded-t-lg border border-base-300 border-b-0"
        @request-close="handleRequestClose"
      />

      <div class="flex-1 min-h-0 flex flex-col overflow-hidden rounded-b-lg border border-base-300 bg-base-100">
        <div class="flex-1 overflow-y-auto p-4">
          <TextEditorCard
            v-bind:key="activeTab.id"
            v-bind:content="activeTab.content"
            v-bind:title="activeTab.title"
            v-bind:is-new="activeTab.isNew"
            v-bind:document-id="activeTab.documentId"
            v-bind:tags="activeTabTags"
            icon="heroicons:document-text"
            @update:content="(val: string) => updateActiveTab('content', val)"
            @update:title="(val: string) => updateActiveTab('title', val)"
            @update:is-new="(val: boolean) => updateActiveTab('isNew', val)"
            @update:document-id="(val: string) => updateActiveTab('documentId', val)"
          />
        </div>

        <div class="flex justify-between gap-2 p-3 border-t border-base-300 bg-base-200/40">
          <button type="button" class="btn btn-primary btn-sm gap-2" @click="handleSave">
            <Icon icon="heroicons:check" />
            Save
          </button>
          <button
            type="button"
            class="btn btn-ghost btn-sm gap-2"
            @click="handleRequestClose(activeTab.id)"
          >
            <Icon icon="heroicons:x-mark" />
            Close
          </button>
        </div>
      </div>
    </section>

    <!-- Empty state -->
    <section
      v-else
      class="flex-1 flex flex-col items-center justify-center gap-3 text-base-content/40"
    >
      <Icon icon="heroicons:document-text" class="text-6xl opacity-40" />
      <p class="text-lg">
        Pick a document to start editing
      </p>
      <p class="text-sm opacity-70">
        Select one from the list, or create a new entry
      </p>
    </section>

    <!-- Chunk / embed modal -->
    <ChunkEditorModal
      v-if="embedDocumentId"
      v-bind:show="showEmbedModal"
      v-bind:document-id="embedDocumentId"
      @close="closeEmbedModal"
    />

    <!-- Unsaved-changes confirmation dialog -->
    <dialog
      v-if="showCloseConfirm"
      data-testid="close-confirm-dialog"
      class="modal modal-open"
    >
      <div class="modal-box">
        <h3 class="text-lg font-bold">
          Discard unsaved changes?
        </h3>
        <p class="py-4">
          This document has unsaved edits. Closing the tab will discard them.
        </p>
        <div class="modal-action">
          <button
            type="button"
            data-testid="close-confirm-cancel"
            class="btn btn-ghost"
            @click="cancelClose"
          >
            Cancel
          </button>
          <button
            type="button"
            data-testid="close-confirm-accept"
            class="btn btn-error"
            @click="confirmClose"
          >
            Discard &amp; close
          </button>
        </div>
      </div>
    </dialog>
  </div>
</template>

<style scoped>
.workspace-picker {
  /* Fixed, comfortable sidebar width; never collapses or sprawls. */
  width: 20rem;
  flex: 0 0 20rem;
}

@media (max-width: 1024px) {
  .workspace-picker {
    width: 16rem;
    flex-basis: 16rem;
  }
}
</style>
