<template>
  <main class="space-y-6">
    <header>
      <p class="text-sm font-semibold uppercase tracking-[0.2em] text-sky-700">Archive search</p>
      <h1 class="mt-1 text-3xl font-bold text-slate-950">Search</h1>
    </header>

    <form class="rounded-xl border border-slate-200 bg-white p-4 shadow-sm" @submit.prevent="runSearch">
      <div class="flex flex-col gap-3 sm:flex-row">
        <input v-model="query" class="min-w-0 flex-1 rounded-lg border border-slate-300 px-4 py-3 outline-none focus:border-sky-600 focus:ring-2 focus:ring-sky-100" type="search" placeholder="Search email, filenames, or OCR text" />
        <button class="rounded-lg bg-sky-700 px-5 py-3 font-semibold text-white hover:bg-sky-800" type="submit">Search</button>
      </div>
      <div class="mt-4 grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
        <select v-model="searchType" class="rounded-lg border border-slate-300 px-3 py-2 text-sm"><option value="all">All results</option><option value="email">Emails</option><option value="attachment">Attachments</option></select>
        <input v-model="dateFrom" class="rounded-lg border border-slate-300 px-3 py-2 text-sm" type="date" aria-label="Date from" />
        <input v-model="dateTo" class="rounded-lg border border-slate-300 px-3 py-2 text-sm" type="date" aria-label="Date to" />
        <select v-model="tag" class="rounded-lg border border-slate-300 px-3 py-2 text-sm" aria-label="Tag">
          <option value="">Any tag</option>
          <option v-for="tagOption in tags" :key="tagOption.id" :value="tagOption.name">{{ tagOption.name }} ({{ tagOption.email_count }})</option>
        </select>
        <input v-model="mimeType" class="rounded-lg border border-slate-300 px-3 py-2 text-sm" type="text" placeholder="MIME type" />
      </div>
      <label class="mt-3 inline-flex items-center gap-2 text-sm text-slate-600"><input v-model="hasAttachments" type="checkbox" class="h-4 w-4 rounded border-slate-300" /> Has attachments</label>
    </form>

    <p v-if="error" class="rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700">{{ error }}</p>
    <p v-if="loading" class="text-sm text-slate-500">Searching…</p>

    <section v-if="searched && !loading" class="space-y-6">
      <article v-if="showEmails" class="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-sm">
        <header class="border-b border-slate-200 px-5 py-4 font-bold text-slate-900">Emails</header>
        <div v-if="emails.length === 0" class="px-5 py-8 text-sm text-slate-500">No matching emails.</div>
        <div v-else class="divide-y divide-slate-100">
          <div v-for="email in emails" :key="email.id" class="flex items-center gap-3 px-5 py-4 hover:bg-slate-50">
            <RouterLink :to="`/emails/${email.id}`" class="min-w-0 flex-1">
              <p class="font-semibold text-slate-900">{{ email.subject || '(No subject)' }}</p>
              <p class="mt-1 text-sm text-slate-500">{{ email.sender }} · {{ formatDate(email.date_sent) }}</p>
            </RouterLink>
            <button type="button" aria-label="Trash" title="Move to Trash" class="shrink-0 rounded border border-red-300 p-2 text-red-700 hover:bg-red-50" @click="openTrash(email)">
              <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" class="h-4 w-4" aria-hidden="true">
                <path d="M3 6h18" /><path d="M8 6V4h8v2" /><path d="M19 6l-1 14H6L5 6" /><path d="M10 11v5" /><path d="M14 11v5" />
              </svg>
            </button>
          </div>
        </div>
        <footer v-if="emailTotal > perPage" class="flex items-center justify-between border-t border-slate-200 px-5 py-3 text-sm">
          <button class="rounded border border-slate-300 px-3 py-1.5 disabled:opacity-40" :disabled="emailPage <= 1" @click="changeEmailPage(emailPage - 1)">Previous</button>
          <span class="text-slate-500">Page {{ emailPage }} of {{ emailPageCount(emailTotal) }}</span>
          <button class="rounded border border-slate-300 px-3 py-1.5 disabled:opacity-40" :disabled="emailPage >= emailPageCount(emailTotal)" @click="changeEmailPage(emailPage + 1)">Next</button>
        </footer>
      </article>

      <article v-if="showAttachments" class="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-sm">
        <header class="border-b border-slate-200 px-5 py-4 font-bold text-slate-900">Attachments</header>
        <div v-if="attachments.length === 0" class="px-5 py-8 text-sm text-slate-500">No matching attachments.</div>
        <div v-else class="divide-y divide-slate-100">
          <RouterLink v-for="attachment in attachments" :key="attachment.id" :to="`/attachments/${attachment.id}`" class="flex items-center justify-between gap-4 px-5 py-4 hover:bg-slate-50">
            <div><p class="font-semibold text-slate-900">{{ attachment.filename }}</p><p class="mt-1 text-sm text-slate-500">{{ attachment.mime_type }}</p></div>
            <span class="text-xs text-slate-400">{{ formatSize(attachment.size) }}</span>
          </RouterLink>
        </div>
        <footer v-if="attachmentTotal > perPage" class="flex items-center justify-between border-t border-slate-200 px-5 py-3 text-sm">
          <button class="rounded border border-slate-300 px-3 py-1.5 disabled:opacity-40" :disabled="attachmentPage <= 1" @click="changeAttachmentPage(attachmentPage - 1)">Previous</button>
          <span class="text-slate-500">Page {{ attachmentPage }} of {{ emailPageCount(attachmentTotal) }}</span>
          <button class="rounded border border-slate-300 px-3 py-1.5 disabled:opacity-40" :disabled="attachmentPage >= emailPageCount(attachmentTotal)" @click="changeAttachmentPage(attachmentPage + 1)">Next</button>
        </footer>
      </article>
    </section>

    <div v-if="trashEmail" class="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/50 p-4" role="dialog" aria-modal="true" @click.self="cancelTrash" @keydown.esc="cancelTrash">
      <div class="w-full max-w-md rounded-xl bg-white p-6 shadow-xl">
        <h2 class="text-xl font-bold">Move email to Trash?</h2>
        <p class="mt-3 text-sm">{{ trashEmail.subject || '(No subject)' }} — {{ trashEmail.sender || 'Unknown sender' }}</p>
        <p class="mt-2 text-sm text-slate-600">This hides the email locally and keeps it for recovery. It does not delete anything from Gmail.</p>
        <label class="mt-5 block text-sm font-semibold">Type DELETE
          <input v-model="trashConfirm" class="mt-2 w-full rounded border border-slate-300 px-3 py-2" />
        </label>
        <div class="mt-6 flex justify-end gap-3">
          <button class="rounded border border-slate-300 px-4 py-2" @click="cancelTrash">Cancel</button>
          <button class="rounded bg-red-700 px-4 py-2 font-semibold text-white disabled:opacity-40" :disabled="trashConfirm !== 'DELETE' || trashBusy" @click="confirmTrash">Move to Trash</button>
        </div>
      </div>
    </div>
  </main>
</template>

<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { api } from '../api'
import type { AttachmentSummary, EmailSummary, SearchResponse, TagSummary } from '../types'

const query = ref('')
const searchType = ref<'all' | 'email' | 'attachment'>('all')
const dateFrom = ref('')
const dateTo = ref('')
const tag = ref('')
const tags = ref<TagSummary[]>([])
const mimeType = ref('')
const hasAttachments = ref(false)
const searched = ref(false)
const loading = ref(false)
const error = ref('')
const emails = ref<EmailSummary[]>([])
const attachments = ref<AttachmentSummary[]>([])
const emailPage = ref(1)
const attachmentPage = ref(1)
const emailTotal = ref(0)
const attachmentTotal = ref(0)
const perPage = 20
const trashEmail = ref<EmailSummary | null>(null)
const trashConfirm = ref('')
const trashBusy = ref(false)
let timer: number | undefined

const showEmails = computed(() => searchType.value !== 'attachment')
const showAttachments = computed(() => searchType.value !== 'email')

function formatDate(value: string | null) { return value ? new Date(value).toLocaleDateString() : 'Unknown date' }
function formatSize(size: number) { return size < 1024 * 1024 ? `${Math.max(1, Math.round(size / 1024))} KB` : `${(size / 1024 / 1024).toFixed(1)} MB` }
function emailPageCount(total: number) { return Math.max(1, Math.ceil(total / perPage)) }

async function runSearch() {
  // A search runs with text, with a filter, or both — but not with neither.
  if (!query.value.trim() && !dateFrom.value && !dateTo.value && !tag.value.trim() && !mimeType.value.trim() && !hasAttachments.value) return
  window.clearTimeout(timer)
  loading.value = true
  error.value = ''
  const activePage = searchType.value === 'attachment' ? attachmentPage.value : emailPage.value
  const params = new URLSearchParams({ search_type: searchType.value, page: String(activePage), per_page: String(perPage) })
  if (query.value.trim()) params.set('q', query.value.trim())
  if (dateFrom.value) params.set('date_from', new Date(`${dateFrom.value}T00:00:00`).toISOString())
  if (dateTo.value) params.set('date_to', new Date(`${dateTo.value}T23:59:59`).toISOString())
  if (tag.value.trim()) params.set('tag', tag.value.trim())
  if (mimeType.value.trim()) params.set('mime_type', mimeType.value.trim())
  if (hasAttachments.value) params.set('has_attachments', 'true')
  try {
    if (searchType.value === 'all') {
      const emailParams = new URLSearchParams(params)
      emailParams.set('search_type', 'email')
      emailParams.set('page', String(emailPage.value))
      const attachmentParams = new URLSearchParams(params)
      attachmentParams.set('search_type', 'attachment')
      attachmentParams.set('page', String(attachmentPage.value))
      const [emailResult, attachmentResult] = await Promise.all([
        api.search(emailParams) as Promise<SearchResponse>,
        api.search(attachmentParams) as Promise<SearchResponse>,
      ])
      emails.value = emailResult.emails || []
      attachments.value = attachmentResult.attachments || []
      emailTotal.value = emailResult.email_total || 0
      attachmentTotal.value = attachmentResult.attachment_total || 0
    } else {
      const result = await api.search(params) as SearchResponse
      emails.value = result.emails || []
      attachments.value = result.attachments || []
      emailTotal.value = result.email_total || 0
      attachmentTotal.value = result.attachment_total || 0
    }
    searched.value = true
  } catch (err) {
    error.value = err instanceof Error ? err.message : 'Search failed'
  } finally {
    loading.value = false
  }
}

function changeEmailPage(page: number) {
  emailPage.value = page
  void runSearch()
}

function changeAttachmentPage(page: number) {
  attachmentPage.value = page
  void runSearch()
}

function openTrash(email: EmailSummary) {
  trashEmail.value = email
  trashConfirm.value = ''
}

function cancelTrash() {
  trashEmail.value = null
  trashConfirm.value = ''
}

async function confirmTrash() {
  if (!trashEmail.value || trashConfirm.value !== 'DELETE') return
  trashBusy.value = true
  try {
    await api.deleteEmail(trashEmail.value.id)
    trashEmail.value = null
    trashConfirm.value = ''
    await runSearch()
  } catch (err) {
    error.value = err instanceof Error ? err.message : 'Unable to move email to Trash'
  } finally {
    trashBusy.value = false
  }
}

watch(query, () => {
  window.clearTimeout(timer)
  if (query.value.trim().length >= 2) timer = window.setTimeout(runSearch, 350)
})

onMounted(async () => {
  try {
    const result = await api.tags() as { tags: TagSummary[] }
    tags.value = result.tags || []
  } catch { tags.value = [] }
})
</script>
