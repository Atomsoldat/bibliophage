import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import ContextDocumentsPanel from './ContextDocumentsPanel.vue'

function hit(overrides: Record<string, unknown> = {}) {
  return {
    chunkId: 'c1',
    documentId: 'doc-1',
    documentName: 'Player\'s Handbook',
    content: 'the rules say ...',
    similarity: 0,
    scoreFinal: 0.82,
    scoreSemantic: 0.6,
    whyMatched: 'matched on meaning',
    documentType: 'rules',
    isMemory: false,
    documentTags: [
      { name: 'document_type', values: ['rules'] },
      { name: 'genre', values: ['fantasy'] },
    ],
    ...overrides,
  }
}

describe('contextDocumentsPanel', () => {
  it('shows a drop summary with total and a per-reason breakdown', () => {
    const wrapper = mount(ContextDocumentsPanel, {
      props: {
        retrievedChunks: [hit()],
        droppedHits: [
          { reason: 'over_max_hits', count: 5 },
          { reason: 'missing_document', count: 2 },
        ],
      },
    })
    const summary = wrapper.find('[data-testid=drop-summary]')
    expect(summary.exists()).toBe(true)
    // total dropped = 7
    expect(summary.text()).toContain('7')
    // per-reason breakdown available (rendered, revealed on hover/disclosure)
    const breakdown = wrapper.find('[data-testid=drop-breakdown]')
    expect(breakdown.text()).toContain('over_max_hits')
    expect(breakdown.text()).toContain('5')
    expect(breakdown.text()).toContain('missing_document')
    expect(breakdown.text()).toContain('2')
  })

  it('expanding a hit reveals content, metadata, scores, and why-matched', async () => {
    const wrapper = mount(ContextDocumentsPanel, {
      props: { retrievedChunks: [hit()], droppedHits: [] },
    })
    // collapsed by default: detail not shown
    expect(wrapper.find('[data-testid=hit-detail-0]').exists()).toBe(false)
    await wrapper.find('[data-testid=hit-toggle-0]').trigger('click')
    const detail = wrapper.find('[data-testid=hit-detail-0]')
    expect(detail.exists()).toBe(true)
    expect(detail.text()).toContain('the rules say')
    expect(detail.text()).toContain('matched on meaning')
    expect(detail.text()).toContain('rules') // document_type
    expect(detail.text()).toContain('genre') // a tag name
    expect(detail.text()).toContain('0.82') // final score shown
  })

  it('marks a memory hit as memory, not a document', async () => {
    const wrapper = mount(ContextDocumentsPanel, {
      props: {
        retrievedChunks: [
          hit({
            documentId: '',
            documentName: 'Conversation memory',
            isMemory: true,
            documentType: undefined,
            documentTags: [],
            whyMatched: undefined,
          }),
        ],
        droppedHits: [],
      },
    })
    await wrapper.find('[data-testid=hit-toggle-0]').trigger('click')
    const detail = wrapper.find('[data-testid=hit-detail-0]')
    expect(detail.text().toLowerCase()).toContain('memory')
  })

  it('renders a minimal view when nothing dropped and nothing expanded', () => {
    const wrapper = mount(ContextDocumentsPanel, {
      props: {
        retrievedChunks: [
          // a pgvector-fallback-shaped chunk: only legacy fields
          {
            chunkId: 'c1',
            documentId: 'doc-1',
            documentName: 'Doc',
            content: 'text',
            similarity: 0.73,
          },
        ],
        droppedHits: [],
      },
    })
    // no drop summary when nothing dropped
    expect(wrapper.find('[data-testid=drop-summary]').exists()).toBe(false)
    // hit listed but detail collapsed
    expect(wrapper.find('[data-testid=hit-0]').exists()).toBe(true)
    expect(wrapper.find('[data-testid=hit-detail-0]').exists()).toBe(false)
  })
})
