<template>
  <main class="space-y-6">
    <header>
      <p class="text-sm font-semibold uppercase tracking-[0.2em] text-slate-500">Maintenance</p>
      <h1 class="mt-1 text-3xl font-bold text-slate-950">Settings</h1>
    </header>

    <section class="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
      <h2 class="font-bold text-slate-900">Trash</h2>
      <p class="mt-1 text-sm text-slate-500">Restore deleted emails or permanently purge them manually. Trash is not auto-purged.</p>
      <div class="mt-4 divide-y divide-slate-100">
        <div v-for="email in trash" :key="email.id" class="flex items-center justify-between gap-4 py-3">
          <div><p class="font-semibold">{{ email.subject || '(No subject)' }}</p><p class="text-xs text-slate-500">{{ email.sender }}</p></div>
          <div class="flex gap-2">
            <button class="rounded border border-slate-300 px-3 py-1.5 text-sm" @click="restore(email.id)">Restore</button>
            <button class="rounded border border-red-300 px-3 py-1.5 text-sm text-red-700" @click="openPurge(email)">Delete forever</button>
          </div>
        </div>
        <p v-if="trash.length === 0" class="py-4 text-sm text-slate-500">Trash is empty.</p>
      </div>
    </section>

    <section class="rounded-xl border border-red-200 bg-red-50 p-5">
      <h2 class="font-bold text-red-950">Danger Zone</h2>
      <p class="mt-2 text-sm text-red-800">Drop the local database and re-download the entire Inbox from Gmail.</p>
      <button class="mt-4 rounded-lg bg-red-700 px-4 py-2 text-sm font-semibold text-white" @click="showReset = true">Drop database and re-sync</button>
    </section>

    <div v-if="showReset" class="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/50 p-4" role="dialog" aria-modal="true" @click.self="showReset=false" @keydown.esc="showReset=false">
      <div class="w-full max-w-lg rounded-xl bg-white p-6 shadow-xl">
        <h2 class="text-xl font-bold text-slate-950">Drop database and re-sync?</h2>
        <p class="mt-3 text-sm text-slate-600">This creates an encrypted backup and database snapshot, deletes the local database, and downloads the whole Inbox again from Gmail.</p>
        <p class="mt-2 text-sm font-semibold text-slate-700">The local database and saved email/attachment files are cleared, then re-downloaded from Gmail. Gmail is not modified.</p>
        <label class="mt-5 block text-sm font-semibold">Type RESET to continue
          <input v-model="resetConfirm" class="mt-2 w-full rounded border border-slate-300 px-3 py-2" />
        </label>
        <div class="mt-6 flex justify-end gap-3">
          <button class="rounded border border-slate-300 px-4 py-2" @click="showReset=false">Cancel</button>
          <button class="rounded bg-red-700 px-4 py-2 font-semibold text-white disabled:opacity-40" :disabled="resetConfirm !== 'RESET'" @click="resetDatabase">Drop database and re-sync</button>
        </div>
        <p v-if="message" class="mt-4 text-sm text-slate-700">{{ message }}</p>
      </div>
    </div>

    <div v-if="purgeEmail" class="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/50 p-4" role="dialog" aria-modal="true" @click.self="purgeEmail=null" @keydown.esc="purgeEmail=null">
      <div class="w-full max-w-md rounded-xl bg-white p-6 shadow-xl">
        <h2 class="text-xl font-bold">Delete forever?</h2>
        <p class="mt-3 text-sm">{{ purgeEmail.subject || '(No subject)' }} — {{ purgeEmail.sender }}</p>
        <p class="mt-2 text-sm text-red-700">This cannot be undone. It does not delete anything from Gmail.</p>
        <label class="mt-5 block text-sm font-semibold">Type DELETE FOREVER
          <input v-model="purgeConfirm" class="mt-2 w-full rounded border border-slate-300 px-3 py-2" />
        </label>
        <div class="mt-6 flex justify-end gap-3">
          <button class="rounded border border-slate-300 px-4 py-2" @click="purgeEmail=null">Cancel</button>
          <button class="rounded bg-red-700 px-4 py-2 font-semibold text-white disabled:opacity-40" :disabled="purgeConfirm !== 'DELETE FOREVER'" @click="purgeForever">Delete forever</button>
        </div>
      </div>
    </div>
  </main>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { api } from '../api'
import type { EmailSummary } from '../types'

const trash = ref<EmailSummary[]>([])
const showReset = ref(false)
const resetConfirm = ref('')
const purgeEmail = ref<EmailSummary | null>(null)
const purgeConfirm = ref('')
const message = ref('')

async function loadTrash() {
  const result = await api.trash() as { emails: EmailSummary[] }
  trash.value = result.emails
}
async function restore(id: number) { await api.restoreEmail(id); await loadTrash() }
function openPurge(email: EmailSummary) { purgeEmail.value = email; purgeConfirm.value = '' }
async function purgeForever() { if (!purgeEmail.value) return; await api.permanentlyDeleteEmail(purgeEmail.value.id); purgeEmail.value = null; await loadTrash() }
async function resetDatabase() {
  message.value = 'Resetting…'
  const result = await api.resetDatabase(resetConfirm.value) as { status: string }
  message.value = result.status === 'reset' ? 'Database reset and full sync started.' : 'Reset submitted.'
  showReset.value = false
  resetConfirm.value = ''
}

onMounted(loadTrash)
</script>
