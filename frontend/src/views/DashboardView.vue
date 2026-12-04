<template>
  <main class="space-y-8">
    <section class="flex flex-col gap-4 sm:flex-row sm:items-end sm:justify-between">
      <div>
        <p class="text-sm font-semibold uppercase tracking-[0.2em] text-sky-700">Family archive</p>
        <h1 class="mt-1 text-3xl font-bold text-slate-950">Dashboard</h1>
      </div>
      <button class="rounded-lg bg-sky-700 px-4 py-2 text-sm font-semibold text-white shadow-sm hover:bg-sky-800 disabled:opacity-60" :disabled="syncStatus?.status === 'running'" @click="startSync">
        {{ syncStatus?.status === 'running' ? 'Syncing…' : 'Sync now' }}
      </button>
    </section>

    <p v-if="error" class="rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700">{{ error }}</p>

    <section class="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
      <article v-for="card in cards" :key="card.label" class="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
        <p class="text-sm text-slate-500">{{ card.label }}</p>
        <p class="mt-2 text-2xl font-bold text-slate-900">{{ card.value }}</p>
      </article>
    </section>

    <section class="grid gap-6 lg:grid-cols-[2fr_1fr]">
      <article class="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-sm">
        <header class="border-b border-slate-200 px-5 py-4">
          <h2 class="font-bold text-slate-900">Recent additions</h2>
        </header>
        <div v-if="loading" class="px-5 py-8 text-sm text-slate-500">Loading emails…</div>
        <div v-else-if="recent.length === 0" class="px-5 py-8 text-sm text-slate-500">No archived emails yet.</div>
        <div v-else class="divide-y divide-slate-100">
          <div v-for="email in recent" :key="email.id" class="flex items-center gap-3 px-5 py-4 hover:bg-slate-50">
            <RouterLink :to="`/emails/${email.id}`" class="min-w-0 flex-1">
              <div class="flex items-start justify-between gap-4">
                <div class="min-w-0">
                  <p class="truncate font-semibold text-slate-900">{{ email.subject || '(No subject)' }}</p>
                  <p class="mt-1 truncate text-sm text-slate-500">{{ email.sender || 'Unknown sender' }}</p>
                </div>
                <time class="shrink-0 text-xs text-slate-400">{{ formatDate(email.date_sent) }}</time>
              </div>
            </RouterLink>
            <button type="button" aria-label="Trash" title="Move to Trash" class="shrink-0 rounded border border-red-300 p-2 text-red-700 hover:bg-red-50" @click="openTrash(email)">
              <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" class="h-4 w-4" aria-hidden="true">
                <path d="M3 6h18" /><path d="M8 6V4h8v2" /><path d="M19 6l-1 14H6L5 6" /><path d="M10 11v5" /><path d="M14 11v5" />
              </svg>
            </button>
          </div>
        </div>
        <footer v-if="recent.length > 0 || recentTotal > 0" class="flex flex-wrap items-center justify-between gap-3 border-t border-slate-200 px-5 py-3 text-sm">
          <label class="flex items-center gap-2 text-slate-600">Per page
            <select :value="recentPerPage" aria-label="Emails per page" class="rounded border border-slate-300 px-2 py-1.5" @change="onPerPageChange">
              <option v-for="option in perPageOptions" :key="option" :value="option">{{ option }}</option>
            </select>
          </label>
          <div class="flex items-center gap-2">
            <button class="rounded border border-slate-300 px-3 py-1.5 disabled:opacity-40" :disabled="recentPage <= 1" @click="archive.goToRecentPage(recentPage - 1)">Previous</button>
            <button v-for="page in pageNumbers" :key="page" :aria-current="page === recentPage ? 'page' : undefined" :class="['rounded border px-3 py-1.5', page === recentPage ? 'border-sky-700 bg-sky-700 font-semibold text-white' : 'border-slate-300']" @click="archive.goToRecentPage(page)">{{ page }}</button>
            <span class="text-slate-500">Page {{ recentPage }} of {{ recentPageCount }}</span>
            <button class="rounded border border-slate-300 px-3 py-1.5 disabled:opacity-40" :disabled="recentPage >= recentPageCount" @click="archive.goToRecentPage(recentPage + 1)">Next</button>
          </div>
        </footer>
      </article>

      <article class="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
        <h2 class="font-bold text-slate-900">Sync status</h2>
        <dl class="mt-4 space-y-3 text-sm">
          <div class="flex justify-between gap-3"><dt class="text-slate-500">State</dt><dd class="font-semibold capitalize">{{ syncStatus?.status || 'Unknown' }}</dd></div>
          <div class="flex justify-between gap-3"><dt class="text-slate-500">Last sync</dt><dd class="text-right">{{ formatDate(syncStatus?.last_sync) }}</dd></div>
          <div class="flex justify-between gap-3"><dt class="text-slate-500">Processed</dt><dd>{{ syncStatus?.processed ?? 0 }}</dd></div>
          <div class="flex justify-between gap-3"><dt class="text-slate-500">Failed</dt><dd>{{ syncStatus?.failed ?? 0 }}</dd></div>
        </dl>
        <p v-if="syncStatus?.last_error" class="mt-4 rounded-lg bg-red-50 p-3 text-xs text-red-700">{{ syncStatus.last_error }}</p>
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
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { storeToRefs } from 'pinia'
import { useArchiveStore, PER_PAGE_OPTIONS } from '../stores/archive'
import type { EmailSummary } from '../types'

const archive = useArchiveStore()
const { stats, syncStatus, recent, recentPage, recentPerPage, recentTotal, recentPageCount, loading, error } = storeToRefs(archive)
let pollTimer: number | undefined

const perPageOptions = PER_PAGE_OPTIONS
const pageNumbers = computed(() => Array.from({ length: recentPageCount.value }, (_, i) => i + 1))

function onPerPageChange(event: Event) {
  const value = Number((event.target as HTMLSelectElement).value)
  void archive.setRecentPerPage(value)
}

const cards = computed(() => [
  { label: 'Emails', value: stats.value?.total_emails.toLocaleString() ?? '—' },
  { label: 'Attachments', value: stats.value?.total_attachments.toLocaleString() ?? '—' },
  { label: 'Tags', value: stats.value?.total_tags.toLocaleString() ?? '—' },
  { label: 'Storage', value: stats.value?.storage_human ?? '—' },
])

function formatDate(value: string | null | undefined) {
  if (!value) return 'Never'
  const date = new Date(value)
  return Number.isNaN(date.valueOf()) ? value : date.toLocaleString()
}

async function refreshSyncStatus() {
  const status = await archive.refreshSyncStatus()
  if (status && status.status !== 'running') {
    window.clearInterval(pollTimer)
    pollTimer = undefined
    await archive.loadDashboard()
  }
}

async function startSync() {
  await archive.startSync()
  await refreshSyncStatus()
  if (syncStatus.value?.status === 'running') {
    pollTimer = window.setInterval(refreshSyncStatus, 2000)
  }
}

const trashEmail = ref<EmailSummary | null>(null)
const trashConfirm = ref('')
const trashBusy = ref(false)

function openTrash(email: EmailSummary) {
  trashEmail.value = email
  trashConfirm.value = ''
}

function cancelTrash() {
  trashEmail.value = null
  trashConfirm.value = ''
}

async function confirmTrash() {
  if (!trashEmail.value) return
  trashBusy.value = true
  try {
    await archive.moveToTrash(trashEmail.value.id)
    trashEmail.value = null
  } catch {
    // Handle error
  } finally {
    trashBusy.value = false
  }
}

onMounted(archive.loadDashboard)
onUnmounted(() => window.clearInterval(pollTimer))
</script>
