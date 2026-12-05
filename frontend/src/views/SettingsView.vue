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

    <section class="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
      <h2 class="font-bold text-slate-900">Backup &amp; Restore</h2>
      <p class="mt-1 text-sm text-slate-500">Create an encrypted backup, verify one, or restore one. Restoring replaces the current database and files — no restart needed — and a snapshot of the current database is taken first.</p>
      <div class="mt-4">
        <button class="rounded bg-slate-900 px-4 py-2 text-sm font-semibold text-white disabled:opacity-40" :disabled="creatingBackup" @click="createBackup">Create backup</button>
      </div>
      <p v-if="backupMessage" class="mt-3 text-sm text-slate-700">{{ backupMessage }}</p>
      <div class="mt-4 divide-y divide-slate-100">
        <div v-for="backup in backups" :key="backup.backup_path" class="flex items-center justify-between gap-4 py-3">
          <div>
            <p class="font-semibold">{{ backup.name }}</p>
            <p class="text-xs text-slate-500">{{ formatBackupDate(backup.modified) }} · {{ formatBackupSize(backup.size_bytes) }}</p>
            <p v-if="verifyStatus[backup.backup_path]" class="text-xs text-slate-600">{{ verifyStatus[backup.backup_path] }}</p>
          </div>
          <div class="flex gap-2">
            <button class="rounded border border-slate-300 px-3 py-1.5 text-sm" @click="verify(backup)">Verify</button>
            <button class="rounded border border-slate-300 px-3 py-1.5 text-sm" @click="openRestore(backup)">Restore</button>
          </div>
        </div>
        <p v-if="backups.length === 0" class="py-4 text-sm text-slate-500">No backups yet.</p>
      </div>
      <p v-if="backupError" class="mt-3 text-sm text-red-700">{{ backupError }}</p>
      <p v-if="restoreMessage" class="mt-3 text-sm text-slate-700">{{ restoreMessage }}</p>
    </section>

    <section class="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
      <h2 class="font-bold text-slate-900">Attachments</h2>
      <p class="mt-1 text-sm text-slate-500">Re-run thumbnails and OCR for attachments that are still pending — for example, an image that was skipped as an unsupported type. Attachments already processed are left alone.</p>
      <div class="mt-4">
        <button class="rounded bg-slate-900 px-4 py-2 text-sm font-semibold text-white disabled:opacity-40" :disabled="reprocessing" @click="reprocessAttachments">Reprocess attachments</button>
      </div>
      <p v-if="reprocessMessage" class="mt-3 text-sm text-slate-700">{{ reprocessMessage }}</p>
      <p v-if="reprocessError" class="mt-3 text-sm text-red-700">{{ reprocessError }}</p>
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

    <div v-if="restoreTarget" class="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/50 p-4" role="dialog" aria-modal="true" @click.self="restoreTarget=null" @keydown.esc="restoreTarget=null">
      <div class="w-full max-w-lg rounded-xl bg-white p-6 shadow-xl">
        <h2 class="text-xl font-bold">Restore this backup?</h2>
        <p class="mt-3 text-sm">{{ restoreTarget.name }}</p>
        <p class="mt-2 text-sm text-slate-600">The current database and saved email/attachment files will be replaced by this backup. A snapshot of the current database is taken first. Anything synced after this backup was made will be gone from the archive until it is re-synced from Gmail. Gmail is not modified. No restart is needed.</p>
        <div class="mt-6 flex justify-end gap-3">
          <button class="rounded border border-slate-300 px-4 py-2" @click="restoreTarget=null">Cancel</button>
          <button class="rounded bg-red-700 px-4 py-2 font-semibold text-white disabled:opacity-40" :disabled="restoring" @click="confirmRestore">Restore this backup</button>
        </div>
        <p v-if="restoreMessage" class="mt-4 text-sm text-slate-700">{{ restoreMessage }}</p>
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
import { useArchiveStore } from '../stores/archive'
import type { EmailSummary } from '../types'

interface BackupEntry {
  name: string
  backup_path: string
  size_bytes: number
  modified: string
}

const trash = ref<EmailSummary[]>([])
const showReset = ref(false)
const resetConfirm = ref('')
const purgeEmail = ref<EmailSummary | null>(null)
const purgeConfirm = ref('')
const message = ref('')
const backups = ref<BackupEntry[]>([])
const backupError = ref('')
const verifyStatus = ref<Record<string, string>>({})
const restoreTarget = ref<BackupEntry | null>(null)
const restoreMessage = ref('')
const creatingBackup = ref(false)
const backupMessage = ref('')
const reprocessing = ref(false)
const reprocessMessage = ref('')
const reprocessError = ref('')
const restoring = ref(false)
const archive = useArchiveStore()

async function loadTrash() {
  const result = await api.trash() as { emails: EmailSummary[] }
  trash.value = result.emails
}
async function loadBackups() {
  backupError.value = ''
  try {
    const result = await api.listBackups() as { backups: BackupEntry[] }
    backups.value = result.backups
  } catch (err) {
    backupError.value = err instanceof Error ? err.message : 'Could not list backups.'
  }
}
function formatBackupSize(sizeBytes: number) {
  if (sizeBytes < 1024 * 1024) return `${(sizeBytes / 1024).toFixed(1)} KB`
  return `${(sizeBytes / (1024 * 1024)).toFixed(1)} MB`
}
function formatBackupDate(modified: string) {
  return new Date(modified).toLocaleString()
}
async function createBackup() {
  creatingBackup.value = true
  backupError.value = ''
  backupMessage.value = 'Creating backup…'
  try {
    const result = await api.createBackup() as { file_name?: string }
    backupMessage.value = result.file_name ? `Backup created — ${result.file_name}.` : 'Backup created.'
    await loadBackups()
  } catch (err) {
    backupMessage.value = ''
    backupError.value = err instanceof Error ? `Backup failed: ${err.message}` : 'Backup failed.'
  } finally {
    creatingBackup.value = false
  }
}
async function reprocessAttachments() {
  reprocessing.value = true
  reprocessError.value = ''
  reprocessMessage.value = 'Reprocessing attachments…'
  try {
    const result = await api.reprocessAttachments() as { result?: { processed?: number } }
    const processed = result.result?.processed ?? 0
    reprocessMessage.value = processed === 0
      ? 'No attachments needed reprocessing.'
      : `Reprocessed ${processed} attachment${processed === 1 ? '' : 's'}.`
  } catch (err) {
    reprocessMessage.value = ''
    reprocessError.value = err instanceof Error ? `Reprocessing failed: ${err.message}` : 'Reprocessing failed.'
  } finally {
    reprocessing.value = false
  }
}
async function verify(backup: BackupEntry) {
  verifyStatus.value = { ...verifyStatus.value, [backup.backup_path]: 'Verifying…' }
  try {
    const result = await api.verifyBackup(backup.backup_path) as { members?: string[] }
    const count = result.members ? result.members.length : 0
    verifyStatus.value = { ...verifyStatus.value, [backup.backup_path]: `Verified — ${count} files, backup is intact.` }
  } catch (err) {
    verifyStatus.value = { ...verifyStatus.value, [backup.backup_path]: err instanceof Error ? `Verification failed: ${err.message}` : 'Verification failed.' }
  }
}
function openRestore(backup: BackupEntry) {
  restoreTarget.value = backup
  restoreMessage.value = ''
}
async function confirmRestore() {
  if (!restoreTarget.value) return
  restoring.value = true
  restoreMessage.value = 'Restoring…'
  try {
    const result = await api.restoreBackup(restoreTarget.value.backup_path) as { status: string; restart_required?: boolean }
    restoreMessage.value = result.status === 'restored'
      ? `Restored from ${restoreTarget.value.name}. No restart needed — the Dashboard has been refreshed.`
      : 'Restore submitted.'
    restoreTarget.value = null
    await loadBackups()
    await loadTrash()
    await archive.loadDashboard()
  } catch (err) {
    restoreMessage.value = err instanceof Error ? `Restore failed: ${err.message}` : 'Restore failed.'
  } finally {
    restoring.value = false
  }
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

onMounted(async () => {
  await loadTrash()
  await loadBackups()
})
</script>
