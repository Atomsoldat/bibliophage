import { mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { beforeEach, describe, expect, it } from 'vitest'
import { useEditorTabStore } from '../stores/editorTabs'
import EditorTabStrip from './EditorTabStrip.vue'

beforeEach(() => {
  setActivePinia(createPinia())
})

function mountWithTabs() {
  const store = useEditorTabStore()
  const a = store.openOrFocusTab({ documentId: 'doc-1', title: 'Alpha', content: 'a', isNew: false })
  const b = store.openOrFocusTab({ documentId: 'doc-2', title: 'Beta', content: 'b', isNew: false })
  const c = store.openOrFocusTab({ documentId: 'doc-3', title: 'Gamma', content: 'c', isNew: false })
  const wrapper = mount(EditorTabStrip)
  return { store, wrapper, a, b, c }
}

describe('editorTabStrip', () => {
  it('renders one tab element per open tab', () => {
    const { wrapper } = mountWithTabs()
    expect(wrapper.findAll('[data-testid="editor-tab"]')).toHaveLength(3)
  })

  it('marks the active tab', () => {
    const { wrapper, store, a } = mountWithTabs()
    store.setActiveTab(a)
    // force re-render
    return wrapper.vm.$nextTick().then(() => {
      const active = wrapper.find('[data-testid="editor-tab"].tab-active')
      expect(active.exists()).toBe(true)
      expect(active.text()).toContain('Alpha')
    })
  })

  it('clicking a non-active tab makes it active', async () => {
    const { wrapper, store, c } = mountWithTabs()
    expect(store.activeTabId).toBe(c)
    const tabs = wrapper.findAll('[data-testid="editor-tab"]')
    await tabs[0]!.trigger('click')
    expect(store.activeTabId).not.toBe(c)
  })

  it('clicking the × on a tab emits a close request for that tab, not an immediate close', async () => {
    const { wrapper, store, a } = mountWithTabs()
    const closeBtn = wrapper.find(`[data-testid="editor-tab-close"][data-tab-id="${a}"]`)
    await closeBtn.trigger('click')
    // The strip should ASK the parent to close (so the parent can confirm if dirty),
    // not remove the tab itself.
    expect(wrapper.emitted('requestClose')).toBeTruthy()
    expect(wrapper.emitted('requestClose')![0]).toEqual([a])
    expect(store.tabs).toHaveLength(3)
  })

  it('shows a dirty indicator on dirty tabs only', async () => {
    const { wrapper, store, a } = mountWithTabs()
    store.updateDocument(a, { content: 'changed' })
    await wrapper.vm.$nextTick()
    const dirtyMarks = wrapper.findAll('[data-testid="editor-tab-dirty"]')
    expect(dirtyMarks).toHaveLength(1)
  })
})
