import { createPinia, setActivePinia } from 'pinia'
import { beforeEach, describe, expect, it } from 'vitest'
import { Tag } from '../bibliophage/v1alpha3/tag_pb'
import { useEditorTabStore } from './editorTabs'

beforeEach(() => {
  setActivePinia(createPinia())
})

describe('useEditorTabStore tags', () => {
  it('opens a tab with no tags by default', () => {
    const store = useEditorTabStore()
    const id = store.openOrFocusTab({})
    expect(store.getTab(id)?.tags).toEqual([])
  })

  it('opens a tab carrying the tags it was given', () => {
    const store = useEditorTabStore()
    const tags = [new Tag({ id: 'tag-genre', name: 'genre' })]
    const id = store.openOrFocusTab({ tags })
    expect(store.getTab(id)?.tags).toEqual(tags)
  })

  it('updateDocument updates a tab\'s tags', () => {
    const store = useEditorTabStore()
    const id = store.openOrFocusTab({})
    const tags = [new Tag({ id: 'tag-genre', name: 'genre' })]

    store.updateDocument(id, { tags })

    expect(store.getTab(id)?.tags).toEqual(tags)
  })
})

describe('useEditorTabStore tab model', () => {
  it('exposes tabs and activeTabId', () => {
    const store = useEditorTabStore()
    expect(store.tabs).toEqual([])
    expect(store.activeTabId).toBeNull()
  })

  it('opening a document makes it the active tab', () => {
    const store = useEditorTabStore()
    const id = store.openOrFocusTab({ documentId: 'doc-1', title: 'One' })
    expect(store.tabs).toHaveLength(1)
    expect(store.activeTabId).toBe(id)
  })

  it('setActiveTab changes the active tab', () => {
    const store = useEditorTabStore()
    const a = store.openOrFocusTab({ documentId: 'doc-1' })
    const b = store.openOrFocusTab({ documentId: 'doc-2' })
    expect(store.activeTabId).toBe(b)
    store.setActiveTab(a)
    expect(store.activeTabId).toBe(a)
  })

  it('closing the active tab activates another remaining tab', () => {
    const store = useEditorTabStore()
    const a = store.openOrFocusTab({ documentId: 'doc-1' })
    const b = store.openOrFocusTab({ documentId: 'doc-2' })
    store.setActiveTab(b)
    store.closeTab(b)
    expect(store.activeTabId).toBe(a)
  })

  it('closing the last tab leaves no active tab', () => {
    const store = useEditorTabStore()
    const a = store.openOrFocusTab({ documentId: 'doc-1' })
    store.closeTab(a)
    expect(store.tabs).toHaveLength(0)
    expect(store.activeTabId).toBeNull()
  })
})

describe('useEditorTabStore openOrFocusTab dedup', () => {
  it('opening the same documentId twice focuses the existing tab (no duplicate)', () => {
    const store = useEditorTabStore()
    const first = store.openOrFocusTab({ documentId: 'doc-1', title: 'One' })
    store.openOrFocusTab({ documentId: 'doc-2', title: 'Two' })
    const again = store.openOrFocusTab({ documentId: 'doc-1', title: 'One' })

    expect(again).toBe(first)
    expect(store.tabs).toHaveLength(2)
    expect(store.activeTabId).toBe(first)
  })

  it('opening with an empty documentId always creates a new tab', () => {
    const store = useEditorTabStore()
    const a = store.openOrFocusTab({ documentId: '', isNew: true })
    const b = store.openOrFocusTab({ documentId: '', isNew: true })

    expect(a).not.toBe(b)
    expect(store.tabs).toHaveLength(2)
  })
})

describe('useEditorTabStore dirty tracking', () => {
  it('a freshly opened saved tab is not dirty', () => {
    const store = useEditorTabStore()
    const id = store.openOrFocusTab({ documentId: 'doc-1', content: 'hello', isNew: false })
    expect(store.getTab(id)?.isDirty).toBe(false)
  })

  it('editing content marks the tab dirty', () => {
    const store = useEditorTabStore()
    const id = store.openOrFocusTab({ documentId: 'doc-1', content: 'hello', isNew: false })
    store.updateDocument(id, { content: 'hello world' })
    expect(store.getTab(id)?.isDirty).toBe(true)
  })

  it('reverting content back to the last-saved value leaves the tab clean', () => {
    const store = useEditorTabStore()
    const id = store.openOrFocusTab({ documentId: 'doc-1', content: 'hello', isNew: false })
    store.updateDocument(id, { content: 'hello world' })
    store.updateDocument(id, { content: 'hello' })
    expect(store.getTab(id)?.isDirty).toBe(false)
  })

  it('markSaved clears the dirty flag and updates the saved baseline', () => {
    const store = useEditorTabStore()
    const id = store.openOrFocusTab({ documentId: 'doc-1', content: 'hello', isNew: false })
    store.updateDocument(id, { content: 'hello world' })
    store.markSaved(id)
    expect(store.getTab(id)?.isDirty).toBe(false)
    // editing away from the new baseline dirties again
    store.updateDocument(id, { content: 'hello world!' })
    expect(store.getTab(id)?.isDirty).toBe(true)
  })
})
