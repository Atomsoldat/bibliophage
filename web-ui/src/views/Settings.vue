<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { invoke } from '@tauri-apps/api/core'

import BaseCard from '../components/BaseCard.vue'

const darkMode = ref(true)
const downloading = ref(false)
const downloadMessage = ref<string | null>(null)
const downloadError = ref<string | null>(null)

const embeddingDownloading = ref(false)
const embeddingDownloadMessage = ref<string | null>(null)
const embeddingDownloadError = ref<string | null>(null)

onMounted(() => {
  const savedMode = localStorage.getItem('darkMode')
  darkMode.value = savedMode !== 'false'
  applyDarkMode()
})

function toggleDarkMode() {
  localStorage.setItem('darkMode', darkMode.value.toString())
  applyDarkMode()
}

function applyDarkMode() {
  if (darkMode.value) {
    document.documentElement.setAttribute('data-theme', 'dark')
  }
  else {
    document.documentElement.setAttribute('data-theme', 'light')
  }
}

async function downloadModel() {
  downloading.value = true
  downloadMessage.value = null
  downloadError.value = null
  try {
    downloadMessage.value = await invoke<string>('download_model')
  }
  catch (err) {
    downloadError.value = String(err)
  }
  finally {
    downloading.value = false
  }
}

async function downloadEmbeddingModel() {
  embeddingDownloading.value = true
  embeddingDownloadMessage.value = null
  embeddingDownloadError.value = null
  try {
    embeddingDownloadMessage.value = await invoke<string>('download_embedding_model')
  }
  catch (err) {
    embeddingDownloadError.value = String(err)
  }
  finally {
    embeddingDownloading.value = false
  }
}
</script>

<template>
  <div class="max-w-3xl mx-auto">
    <h1 class="text-4xl font-bold mb-8">
      Settings
    </h1>

    <BaseCard title="Appearance" icon="heroicons:paint-brush">
      <div class="flex justify-between items-center py-4">
        <div>
          <label for="darkModeToggle" class="font-semibold">Dark Mode</label>
          <p class="text-sm opacity-70">
            Enable dark color scheme
          </p>
        </div>
        <input
          id="darkModeToggle"
          v-model="darkMode"
          type="checkbox"
          class="toggle toggle-primary"
          @change="toggleDarkMode"
        >
      </div>
    </BaseCard>

    <BaseCard title="Model Weights" icon="heroicons:arrow-down-tray" class="mt-6">
      <div class="flex justify-between items-center py-4">
        <div>
          <p class="font-semibold">
            Ministral-3-14B-Instruct (Q8_0)
          </p>
          <p class="text-sm opacity-70">
            Downloads the GGUF weights into the local cache directory.
            Preexisting files are verified by sha256 and redownloaded, if they do not match.
          </p>
          <p
            v-if="downloadMessage"
            class="text-sm text-success mt-2"
          >
            {{ downloadMessage }}
          </p>
          <p
            v-if="downloadError"
            class="text-sm text-error mt-2"
          >
            {{ downloadError }}
          </p>
        </div>
        <button
          class="btn btn-primary"
          :disabled="downloading"
          @click="downloadModel"
        >
          {{ downloading ? 'Downloading…' : 'Download model' }}
        </button>
      </div>

      <div class="flex justify-between items-center py-4">
        <div>
          <p class="font-semibold">
            bge-large-en-v1.5 (Q8_0, embeddings)
          </p>
          <p class="text-sm opacity-70">
            Downloads the embedding GGUF into the same local cache directory,
            served by llama-server alongside the chat model.
            Preexisting files are verified by sha256 and redownloaded, if they do not match.
          </p>
          <p
            v-if="embeddingDownloadMessage"
            class="text-sm text-success mt-2"
          >
            {{ embeddingDownloadMessage }}
          </p>
          <p
            v-if="embeddingDownloadError"
            class="text-sm text-error mt-2"
          >
            {{ embeddingDownloadError }}
          </p>
        </div>
        <button
          class="btn btn-primary"
          :disabled="embeddingDownloading"
          @click="downloadEmbeddingModel"
        >
          {{ embeddingDownloading ? 'Downloading…' : 'Download embedding model' }}
        </button>
      </div>
    </BaseCard>
  </div>
</template>
