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
          <RouterLink v-for="email in recent" :key="email.id" :to="`/emails/${email.id}`" class="block px-5 py-4 hover:bg-slate-50">
            <div class="flex items-start justify-between gap-4">
              <div class="min-w-0">
                <p class="truncate font-semibold text-slate-900">{{ email.subject || '(No subject)' }}</p>
                <p class="mt-1 truncate text-sm text-slate-500">{{ email.sender || 'Unknown sender' }}</p>
              </div>
              <time class="shrink-0 text-xs text-slate-400">{{ formatDate(email.date_sent) }}</time>
            </div>
          </RouterLink>
        </div>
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
  </main>
</template>

<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { api } from '../api'
import type { ArchiveStats, EmailSummary, SyncStatus } from '../types'

const stats = ref<ArchiveStats | null>(null)
const syncStatus = ref<SyncStatus | null>(null)
const recent = ref<EmailSummary[]>([])
const loading = ref(true)
const error = ref('')
let pollTimer: number | undefined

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

async function load() {
  loading.value = true
  error.value = ''
  try {
    const [nextStats, nextStatus, emailPage] = await Promise.all([
      api.stats() as Promise<ArchiveStats>,
      api.syncStatus() as Promise<SyncStatus>,
      api.emails(new URLSearchParams({ page: '1', per_page: '8' })),
    ])
    stats.value = nextStats
    syncStatus.value = nextStatus
    recent.value = (emailPage as { emails: EmailSummary[] }).emails
  } catch (err) {
    error.value = err instanceof Error ? err.message : 'Unable to load dashboard'
  } finally {
    loading.value = false
  }
}

async function refreshSyncStatus() {
  try {
    syncStatus.value = await api.syncStatus() as SyncStatus
    if (syncStatus.value.status !== 'running') {
      window.clearInterval(pollTimer)
      pollTimer = undefined
      await load()
    }
  } catch (err) {
    error.value = err instanceof Error ? err.message : 'Unable to check sync status'
  }
}

async function startSync() {
  try {
    await api.triggerSync()
    await refreshSyncStatus()
    pollTimer = window.setInterval(refreshSyncStatus, 2000)
  } catch (err) {
    error.value = err instanceof Error ? err.message : 'Unable to start sync'
  }
}

onMounted(load)
onUnmounted(() => window.clearInterval(pollTimer))
</script>
