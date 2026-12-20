<script setup lang="ts">
import { Icon } from '@iconify/vue'

import { useLogger } from '../composables/useLogger.ts'
import { useEditorTabStore } from '../stores/editorTabs'

const { openOrFocusTab } = useEditorTabStore()
const logger = useLogger()

function handleNewEntry() {
  openOrFocusTab({
    title: 'New Journal Entry',
    content: '',
    documentId: '',
    isNew: true,
  })
  logger.info('Opened new journal entry')
}
</script>

<template>
  <!-- Create New Document Button -->
  <button
    type="button"
    class="btn btn-primary btn-sm btn-square"
    title="New document"
    aria-label="New document"
    @click="handleNewEntry"
  >
    <Icon icon="heroicons:plus" class="text-lg" />
  </button>
</template>
