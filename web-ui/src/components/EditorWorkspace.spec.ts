import { mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { useEditorTabStore } from '../stores/editorTabs'
import EditorWorkspace from './EditorWorkspace.vue'

// The workspace pulls in document browsing + editor children that hit APIs;
// stub those so the layout contract is what we test here.
vi.mock('../composables/useDocumentApi', () => ({
  useDocumentApi: () => ({
    initialise: vi.fn().mockResolvedValue(undefined),
    getDocument: vi.fn().mockResolvedValue({ success: true, document: null }),
    storeDocument: vi.fn().mockResolvedValue({ success: true, document: null }),
    updateDocument: vi.fn().mockResolvedValue({ success: true }),
    searchDocuments: vi.fn().mockResolvedValue({ matches: [], totalCount: 0 }),
    assignTagValue: vi.fn().mockResolvedValue({ success: true, message: '' }),
    removeTagValue: vi.fn().mockResolvedValue({ success: true, message: '' }),
  }),
}))
vi.mock('../composables/useTagApi', () => ({
  useTagApi: () => ({
    initialise: vi.fn().mockResolvedValue(undefined),
    listTags: vi.fn().mockResolvedValue({ success: true, message: '', tags: [] }),
  }),
}))

beforeEach(() => {
  setActivePinia(createPinia())
})

describe('editorWorkspace', () => {
  it('always shows the document picker region', () => {
    const wrapper = mount(EditorWorkspace)
    expect(wrapper.find('[data-testid="workspace-picker"]').exists()).toBe(true)
  })

  it('shows picker and editor regions simultaneously when a tab is open', async () => {
    const store = useEditorTabStore()
    store.openOrFocusTab({ documentId: 'doc-1', title: 'Alpha', content: 'hi', isNew: false })

    const wrapper = mount(EditorWorkspace)
    await wrapper.vm.$nextTick()

    expect(wrapper.find('[data-testid="workspace-picker"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="workspace-editor"]').exists()).toBe(true)
  })

  it('renders the tab strip inside the editor region', async () => {
    const store = useEditorTabStore()
    store.openOrFocusTab({ documentId: 'doc-1', title: 'Alpha', content: 'hi', isNew: false })

    const wrapper = mount(EditorWorkspace)
    await wrapper.vm.$nextTick()

    expect(wrapper.findComponent({ name: 'EditorTabStrip' }).exists()).toBe(true)
  })

  it('shows an empty-state (no editor region) when no tabs are open', () => {
    const wrapper = mount(EditorWorkspace)
    expect(wrapper.find('[data-testid="workspace-editor"]').exists()).toBe(false)
  })
})
