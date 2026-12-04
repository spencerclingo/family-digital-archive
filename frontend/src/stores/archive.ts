import { defineStore } from 'pinia'
import { api } from '../api'
import type { ArchiveStats, EmailSummary, SyncStatus } from '../types'

export const useArchiveStore = defineStore('archive', {
  state: () => ({
    stats: null as ArchiveStats | null,
    syncStatus: null as SyncStatus | null,
    recent: [] as EmailSummary[],
    loading: false,
    error: '' as string,
  }),
  actions: {
    async loadDashboard() {
      this.loading = true
      this.error = ''
      try {
        const [stats, syncStatus, emailPage] = await Promise.all([
          api.stats() as Promise<ArchiveStats>,
          api.syncStatus() as Promise<SyncStatus>,
          api.emails(new URLSearchParams({ page: '1', per_page: '8' })),
        ])
        this.stats = stats
        this.syncStatus = syncStatus
        this.recent = (emailPage as { emails: EmailSummary[] }).emails
      } catch (err) {
        this.error = err instanceof Error ? err.message : 'Unable to load dashboard'
      } finally {
        this.loading = false
      }
    },
    async refreshSyncStatus() {
      try {
        this.syncStatus = await api.syncStatus() as SyncStatus
        return this.syncStatus
      } catch (err) {
        this.error = err instanceof Error ? err.message : 'Unable to check sync status'
        return null
      }
    },
    async startSync() {
      try {
        await api.triggerSync()
        await this.refreshSyncStatus()
      } catch (err) {
        this.error = err instanceof Error ? err.message : 'Unable to start sync'
      }
    },
    async moveToTrash(emailId: number) {
      await api.deleteEmail(emailId)
      await this.loadDashboard()
    },
  },
})
