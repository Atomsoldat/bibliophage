<script setup lang="ts">
import { computed, ref } from 'vue'

// A retrieved hit as carried on the chat metadata chunk. The detail fields
// (score*, whyMatched, documentType, isMemory, documentTags) are optional:
// a pgvector-fallback hit carries only the legacy chunk fields and still
// renders (minimal view).
interface RetrievedTag {
  name: string
  values: string[]
}
interface Hit {
  chunkId: string
  documentId: string
  documentName: string
  content: string
  similarity: number
  scoreFinal?: number
  scoreReranker?: number
  scoreSemantic?: number
  scoreKeyword?: number
  whyMatched?: string
  documentType?: string
  isMemory?: boolean
  documentTags?: RetrievedTag[]
}
interface DroppedHit {
  reason: string
  count: number
}

const props = withDefaults(
  defineProps<{
    retrievedChunks: Hit[]
    droppedHits?: DroppedHit[]
  }>(),
  { droppedHits: () => [] },
)

const totalDropped = computed(() =>
  (props.droppedHits ?? []).reduce((sum, d) => sum + d.count, 0),
)

// Which hits are expanded, keyed by index.
const expanded = ref<Set<number>>(new Set())
function toggle(i: number) {
  const next = new Set(expanded.value)
  if (next.has(i))
    next.delete(i)
  else next.add(i)
  expanded.value = next
}

function scorePairs(hit: Hit): Array<[string, number]> {
  const pairs: Array<[string, number]> = []
  if (hit.scoreFinal !== undefined)
    pairs.push(['final', hit.scoreFinal])
  if (hit.scoreReranker !== undefined)
    pairs.push(['reranker', hit.scoreReranker])
  if (hit.scoreSemantic !== undefined)
    pairs.push(['semantic', hit.scoreSemantic])
  if (hit.scoreKeyword !== undefined)
    pairs.push(['keyword', hit.scoreKeyword])
  return pairs
}
</script>

<template>
  <div class="flex flex-col gap-2" data-testid="context-documents-panel">
    <h2 class="text-sm font-semibold opacity-70">
      Context Documents
    </h2>

    <!-- Drop summary: shown only when hits were dropped. The per-reason
         breakdown is both available on hover (title=) and rendered for
         disclosure. -->
    <div
      v-if="totalDropped > 0"
      data-testid="drop-summary"
      class="text-xs rounded bg-base-200 px-2 py-1 cursor-help"
      v-bind:title="(droppedHits ?? []).map(d => `${d.reason}: ${d.count}`).join('\n')"
    >
      <span class="font-medium">{{ totalDropped }}</span> hit(s) dropped
      <ul data-testid="drop-breakdown" class="mt-1 opacity-70">
        <li v-for="d in droppedHits" v-bind:key="d.reason">
          {{ d.reason }}: {{ d.count }}
        </li>
      </ul>
    </div>

    <!-- Surfaced hits -->
    <div
      v-if="retrievedChunks.length === 0"
      class="text-xs opacity-50"
    >
      No retrieved context.
    </div>
    <ul v-else class="flex flex-col gap-1">
      <li
        v-for="(hit, i) in retrievedChunks"
        v-bind:key="hit.chunkId || i"
        v-bind:data-testid="`hit-${i}`"
        class="rounded border border-base-300"
      >
        <button
          type="button"
          v-bind:data-testid="`hit-toggle-${i}`"
          class="w-full text-left px-2 py-1 text-xs flex items-center gap-1 hover:bg-base-200"
          @click="toggle(i)"
        >
          <span class="opacity-50">{{ expanded.has(i) ? '▾' : '▸' }}</span>
          <span class="truncate">
            {{ hit.isMemory ? 'Conversation memory' : hit.documentName }}
          </span>
          <span
            v-if="hit.isMemory"
            class="badge badge-ghost badge-xs ml-auto"
          >memory</span>
        </button>

        <div
          v-if="expanded.has(i)"
          v-bind:data-testid="`hit-detail-${i}`"
          class="px-2 pb-2 pt-1 text-xs space-y-1 border-t border-base-300"
        >
          <p v-if="hit.whyMatched" class="italic opacity-70">
            {{ hit.whyMatched }}
          </p>

          <!-- Memory vs document framing -->
          <p v-if="hit.isMemory" class="opacity-60">
            From conversation / derived memory (not a document).
          </p>
          <template v-else>
            <p v-if="hit.documentType">
              <span class="opacity-60">type:</span> {{ hit.documentType }}
            </p>
            <p v-if="hit.documentTags && hit.documentTags.length">
              <span class="opacity-60">tags:</span>
              <span
                v-for="tag in hit.documentTags"
                v-bind:key="tag.name"
                class="badge badge-outline badge-xs ml-1"
              >{{ tag.name }}: {{ tag.values.join(', ') }}</span>
            </p>
          </template>

          <!-- Match scores -->
          <p v-if="scorePairs(hit).length" class="opacity-70">
            <span class="opacity-60">scores:</span>
            <span
              v-for="[label, value] in scorePairs(hit)"
              v-bind:key="label"
              class="ml-1"
            >{{ label }} {{ value.toFixed(2) }}</span>
          </p>

          <!-- Retrieved content -->
          <pre class="whitespace-pre-wrap break-words bg-base-200 rounded p-1">{{ hit.content }}</pre>
        </div>
      </li>
    </ul>
  </div>
</template>
