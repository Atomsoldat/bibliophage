import type { Tag } from '../bibliophage/v1alpha3/tag_pb'
import { defineStore } from 'pinia'
import { ref } from 'vue'

export interface EditorTabConfig {
  id: string
  documentId: string
  title: string
  content: string
  isNew: boolean
  tags: Tag[]
  /** Content as of the last successful save (or initial open); dirty = content !== savedContent. */
  savedContent: string
  isDirty: boolean
}

export const useEditorTabStore = defineStore('editorTabs', () => {
  const tabs = ref<EditorTabConfig[]>([])
  const activeTabId = ref<string | null>(null)
  let nextTabId = 1

  /**
   * Open a document as a tab, or focus the existing tab if one is already open
   * for the same non-empty documentId. Tabs with an empty documentId (new,
   * unsaved documents) always open a fresh tab. Returns the tab id.
   */
  function openOrFocusTab(config: {
    documentId?: string
    title?: string
    content?: string
    isNew?: boolean
    tags?: Tag[]
  }): string {
    const documentId = config.documentId ?? ''

    if (documentId) {
      const existing = tabs.value.find(t => t.documentId === documentId)
      if (existing) {
        activeTabId.value = existing.id
        return existing.id
      }
    }

    const tabId = `editor-tab-${nextTabId++}`
    const content = config.content ?? ''
    tabs.value.push({
      id: tabId,
      documentId,
      title: config.title ?? 'New Document',
      content,
      isNew: config.isNew ?? true,
      tags: config.tags ?? [],
      savedContent: content,
      isDirty: false,
    })
    activeTabId.value = tabId
    return tabId
  }

  function closeTab(tabId: string): void {
    const index = tabs.value.findIndex(t => t.id === tabId)
    if (index === -1)
      return

    tabs.value.splice(index, 1)

    if (activeTabId.value === tabId) {
      // Activate a neighbour: prefer the tab now at the same index, else the previous one.
      const next = tabs.value[index] ?? tabs.value[index - 1]
      activeTabId.value = next ? next.id : null
    }
  }

  function setActiveTab(tabId: string): void {
    if (tabs.value.some(t => t.id === tabId))
      activeTabId.value = tabId
  }

  function updateDocument(tabId: string, updates: {
    documentId?: string
    title?: string
    content?: string
    isNew?: boolean
    tags?: Tag[]
  }): void {
    const tab = tabs.value.find(t => t.id === tabId)
    if (!tab)
      return
    if (updates.documentId !== undefined)
      tab.documentId = updates.documentId
    if (updates.title !== undefined)
      tab.title = updates.title
    if (updates.content !== undefined) {
      tab.content = updates.content
      tab.isDirty = tab.content !== tab.savedContent
    }
    if (updates.isNew !== undefined)
      tab.isNew = updates.isNew
    if (updates.tags !== undefined)
      tab.tags = updates.tags
  }

  /** Record that the tab's current content is now the saved baseline. */
  function markSaved(tabId: string): void {
    const tab = tabs.value.find(t => t.id === tabId)
    if (!tab)
      return
    tab.savedContent = tab.content
    tab.isDirty = false
  }

  function getTab(tabId: string) {
    return tabs.value.find(t => t.id === tabId)
  }

  function closeAll(): void {
    tabs.value = []
    activeTabId.value = null
  }

  return {
    tabs,
    activeTabId,
    openOrFocusTab,
    closeTab,
    setActiveTab,
    updateDocument,
    markSaved,
    getTab,
    closeAll,
  }
})
