import { mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { useEditorTabStore } from '../stores/editorTabs'
import EditorWorkspace from './EditorWorkspace.vue'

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

function openTabStrip(wrapper: any) {
  return wrapper.findComponent({ name: 'EditorTabStrip' })
}

describe('editorWorkspace close confirmation', () => {
  it('closes a clean tab immediately with no confirmation dialog', async () => {
    const store = useEditorTabStore()
    const id = store.openOrFocusTab({ documentId: 'doc-1', title: 'A', content: 'x', isNew: false })

    const wrapper = mount(EditorWorkspace)
    await wrapper.vm.$nextTick()

    openTabStrip(wrapper).vm.$emit('requestClose', id)
    await wrapper.vm.$nextTick()

    expect(store.getTab(id)).toBeUndefined()
    expect(wrapper.find('[data-testid="close-confirm-dialog"]').exists()).toBe(false)
  })

  it('prompts before closing a dirty tab and keeps it until confirmed', async () => {
    const store = useEditorTabStore()
    const id = store.openOrFocusTab({ documentId: 'doc-1', title: 'A', content: 'x', isNew: false })
    store.updateDocument(id, { content: 'x changed' })

    const wrapper = mount(EditorWorkspace)
    await wrapper.vm.$nextTick()

    openTabStrip(wrapper).vm.$emit('requestClose', id)
    await wrapper.vm.$nextTick()

    // dialog shown, tab still present
    expect(wrapper.find('[data-testid="close-confirm-dialog"]').exists()).toBe(true)
    expect(store.getTab(id)).toBeDefined()
  })

  it('cancelling the prompt keeps the tab and its content intact', async () => {
    const store = useEditorTabStore()
    const id = store.openOrFocusTab({ documentId: 'doc-1', title: 'A', content: 'x', isNew: false })
    store.updateDocument(id, { content: 'x changed' })

    const wrapper = mount(EditorWorkspace)
    await wrapper.vm.$nextTick()

    openTabStrip(wrapper).vm.$emit('requestClose', id)
    await wrapper.vm.$nextTick()
    await wrapper.find('[data-testid="close-confirm-cancel"]').trigger('click')
    await wrapper.vm.$nextTick()

    expect(store.getTab(id)).toBeDefined()
    expect(store.getTab(id)?.content).toBe('x changed')
    expect(wrapper.find('[data-testid="close-confirm-dialog"]').exists()).toBe(false)
  })

  it('confirming the prompt closes the dirty tab', async () => {
    const store = useEditorTabStore()
    const id = store.openOrFocusTab({ documentId: 'doc-1', title: 'A', content: 'x', isNew: false })
    store.updateDocument(id, { content: 'x changed' })

    const wrapper = mount(EditorWorkspace)
    await wrapper.vm.$nextTick()

    openTabStrip(wrapper).vm.$emit('requestClose', id)
    await wrapper.vm.$nextTick()
    await wrapper.find('[data-testid="close-confirm-accept"]').trigger('click')
    await wrapper.vm.$nextTick()

    expect(store.getTab(id)).toBeUndefined()
    expect(wrapper.find('[data-testid="close-confirm-dialog"]').exists()).toBe(false)
  })
})
