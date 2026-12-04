<template>
  <main v-if="attachment" class="space-y-6">
    <RouterLink :to="emailLink" class="text-sm font-semibold text-sky-700 hover:text-sky-900">← Back to email</RouterLink>
    <header class="flex flex-col gap-4 sm:flex-row sm:items-end sm:justify-between">
      <div><p class="text-sm text-slate-500">Attachment</p><h1 class="mt-1 break-all text-3xl font-bold text-slate-950">{{ attachment.filename }}</h1></div>
      <a :href="downloadUrl" class="rounded-lg bg-sky-700 px-4 py-2 text-center text-sm font-semibold text-white hover:bg-sky-800" download>Download</a>
    </header>

    <section class="grid gap-6 lg:grid-cols-[2fr_1fr]">
      <article class="min-h-96 overflow-hidden rounded-xl border border-slate-200 bg-slate-100 shadow-sm">
        <img v-if="isImage" :src="downloadUrl" :alt="attachment.filename" class="mx-auto max-h-[75vh] object-contain" />
        <iframe v-else-if="isPdf" :src="downloadUrl" title="PDF preview" class="h-[70vh] w-full"></iframe>
        <pre v-else-if="attachment.extracted_text" class="whitespace-pre-wrap p-5 text-sm leading-6 text-slate-700">{{ attachment.extracted_text }}</pre>
        <div v-else class="flex min-h-96 items-center justify-center px-6 text-center text-sm text-slate-500">Preview unavailable. Use Download to open this file.</div>
      </article>

      <article class="h-fit rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
        <h2 class="font-bold text-slate-900">Details</h2>
        <dl class="mt-4 space-y-3 text-sm"><div><dt class="text-slate-500">MIME type</dt><dd class="break-all text-slate-800">{{ attachment.mime_type }}</dd></div><div><dt class="text-slate-500">Size</dt><dd class="text-slate-800">{{ formatSize(attachment.size) }}</dd></div><div><dt class="text-slate-500">SHA-256</dt><dd class="break-all font-mono text-xs text-slate-700">{{ attachment.sha256 }}</dd></div></dl>
        <div v-if="attachment.extracted_text" class="mt-6"><h3 class="font-semibold text-slate-900">OCR text</h3><pre class="mt-2 max-h-72 overflow-auto whitespace-pre-wrap rounded-lg bg-slate-50 p-3 text-xs leading-5 text-slate-700">{{ attachment.extracted_text }}</pre></div>
      </article>
    </section>
  </main>
  <main v-else class="py-12 text-center text-sm text-slate-500">{{ loading ? 'Loading attachment…' : error }}</main>
</template>

<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { apiUrl } from '../api'
import type { AttachmentSummary } from '../types'

const props = defineProps<{ id: string }>()
const attachment = ref<AttachmentSummary | null>(null)
const loading = ref(true)
const error = ref('')

const downloadUrl = computed(() => apiUrl(`/attachments/${props.id}`))
const emailLink = computed(() => attachment.value ? `/emails/${attachment.value.email_id}` : '/')
const isImage = computed(() => attachment.value?.mime_type.startsWith('image/') || false)
const isPdf = computed(() => attachment.value?.mime_type.includes('pdf') || false)

function formatSize(size: number) { return size < 1024 * 1024 ? `${Math.max(1, Math.round(size / 1024))} KB` : `${(size / 1024 / 1024).toFixed(1)} MB` }

async function load() {
  loading.value = true
  error.value = ''
  try {
    const response = await fetch(apiUrl(`/attachments/${props.id}/details`))
    if (!response.ok) throw new Error(`Unable to load attachment details: ${response.status}`)
    attachment.value = await response.json() as AttachmentSummary
  } catch (err) { error.value = err instanceof Error ? err.message : 'Attachment not found' } finally { loading.value = false }
}

onMounted(load)
watch(() => props.id, load)
</script>
