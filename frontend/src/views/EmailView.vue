<template>
  <main v-if="email" class="space-y-6">
    <RouterLink to="/" class="text-sm font-semibold text-sky-700 hover:text-sky-900">← Dashboard</RouterLink>
    <header class="border-b border-slate-200 pb-5">
      <h1 class="text-3xl font-bold leading-tight text-slate-950">{{ email.subject || '(No subject)' }}</h1>
      <dl class="mt-4 grid gap-2 text-sm sm:grid-cols-2">
        <div><dt class="text-slate-500">From</dt><dd class="text-slate-800">{{ email.sender || 'Unknown' }}</dd></div>
        <div><dt class="text-slate-500">Date</dt><dd class="text-slate-800">{{ formatDate(email.date_sent) }}</dd></div>
        <div class="sm:col-span-2"><dt class="text-slate-500">Recipients</dt><dd class="text-slate-800">{{ email.recipients || '—' }}</dd></div>
      </dl>
      <div v-if="email.tags.length" class="mt-4 flex flex-wrap gap-2"><span v-for="tag in email.tags" :key="tag" class="rounded-full bg-sky-50 px-3 py-1 text-xs font-semibold text-sky-800">{{ tag }}</span></div>
      <a :href="apiUrl(`/emails/${email.id}/download`)" class="mt-5 inline-flex rounded-lg border border-slate-300 px-4 py-2 text-sm font-semibold text-slate-700 hover:bg-slate-50" download>Download .eml.gz</a>
    </header>

    <section class="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
      <h2 class="mb-4 font-bold text-slate-900">Message</h2>
      <article v-if="safeHtml" class="email-html max-w-none text-slate-800" v-html="safeHtml"></article>
      <pre v-else class="whitespace-pre-wrap font-sans text-sm leading-7 text-slate-700">{{ email.body_text || 'No readable message body.' }}</pre>
    </section>

    <section class="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
      <h2 class="mb-4 font-bold text-slate-900">Attachments ({{ email.attachments.length }})</h2>
      <div v-if="email.attachments.length === 0" class="text-sm text-slate-500">No attachments.</div>
      <div v-else class="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
        <RouterLink v-for="attachment in email.attachments" :key="attachment.id" :to="`/attachments/${attachment.id}`" class="overflow-hidden rounded-lg border border-slate-200 hover:border-sky-300 hover:shadow-sm">
          <div class="flex h-36 items-center justify-center bg-slate-100">
            <img v-if="isPreviewableImage(attachment.mime_type)" :src="apiUrl(`/attachments/${attachment.id}/thumbnail`)" :alt="attachment.filename" class="h-full w-full object-cover" @error="($event.currentTarget as HTMLImageElement).style.display='none'" />
            <span v-else class="text-3xl font-bold text-slate-400">{{ attachment.extension.toUpperCase() || 'FILE' }}</span>
          </div>
          <div class="p-3"><p class="truncate font-semibold text-slate-900">{{ attachment.filename }}</p><p class="mt-1 text-xs text-slate-500">{{ formatSize(attachment.size) }}</p></div>
        </RouterLink>
      </div>
    </section>
  </main>
  <main v-else class="py-12 text-center text-sm text-slate-500">{{ loading ? 'Loading email…' : error }}</main>
</template>

<script setup lang="ts">
import DOMPurify from 'dompurify'
import { computed, onMounted, ref, watch } from 'vue'
import { api, apiUrl } from '../api'
import type { EmailDetail } from '../types'

const props = defineProps<{ id: string }>()
const email = ref<EmailDetail | null>(null)
const loading = ref(true)
const error = ref('')

const safeHtml = computed(() => email.value?.body_html ? DOMPurify.sanitize(email.value.body_html, { FORBID_TAGS: ['script', 'style', 'iframe', 'object', 'embed'], FORBID_ATTR: ['style'] }) : '')

function formatDate(value: string | null) { if (!value) return 'Unknown date'; const date = new Date(value); return Number.isNaN(date.valueOf()) ? value : date.toLocaleString() }
function formatSize(size: number) { return size < 1024 * 1024 ? `${Math.max(1, Math.round(size / 1024))} KB` : `${(size / 1024 / 1024).toFixed(1)} MB` }
function isPreviewableImage(mime: string) { return mime.startsWith('image/') }

async function load() {
  loading.value = true
  error.value = ''
  try { email.value = await api.email(Number(props.id)) as EmailDetail } catch (err) { error.value = err instanceof Error ? err.message : 'Email not found' } finally { loading.value = false }
}

onMounted(load)
watch(() => props.id, load)
</script>

<style scoped>
.email-html :deep(a) { color: #0369a1; text-decoration: underline; }
.email-html :deep(img) { max-width: 100%; height: auto; }
.email-html :deep(table) { display: block; max-width: 100%; overflow-x: auto; }
</style>
