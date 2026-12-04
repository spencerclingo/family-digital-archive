import { defineStore } from 'pinia'
import { api } from '../api'
import type { ArchiveStats, EmailSummary, SyncStatus } from '../types'

export const PER_PAGE_OPTIONS = [10, 20, 50] as const

export const useArchiveStore = defineStore('archive', {
  state: () => ({
    stats: null as ArchiveStats | null,
    syncStatus: null as SyncStatus | null,
    recent: [] as EmailSummary[],
    recentPage: 1,
    recentPerPage: 10 as number,
    recentTotal: 0,
    loading: false,
    error: '' as string,
  }),
  getters: {
    recentPageCount: (state) => Math.max(1, Math.ceil(state.recentTotal / state.recentPerPage)),
  },
  actions: {
    async loadDashboard() {
      this.loading = true
      this.error = ''
      try {
        const [stats, syncStatus, emailPage] = await Promise.all([
          api.stats() as Promise<ArchiveStats>,
          api.syncStatus() as Promise<SyncStatus>,
          api.emails(new URLSearchParams({ page: String(this.recentPage), per_page: String(this.recentPerPage) })),
        ])
        this.stats = stats
        this.syncStatus = syncStatus
        const page = emailPage as { emails: EmailSummary[]; total?: number }
        this.recent = page.emails
        this.recentTotal = page.total ?? page.emails.length
        // If the current page is now past the last page (e.g. items were
        // trashed), fall back to the last page and refetch once.
        if (this.recentPage > this.recentPageCount && this.recentTotal > 0) {
          this.recentPage = this.recentPageCount
          const refetched = await api.emails(new URLSearchParams({ page: String(this.recentPage), per_page: String(this.recentPerPage) })) as { emails: EmailSummary[]; total?: number }
          this.recent = refetched.emails
          this.recentTotal = refetched.total ?? refetched.emails.length
        }
      } catch (err) {
        this.error = err instanceof Error ? err.message : 'Unable to load dashboard'
      } finally {
        this.loading = false
      }
    },
    async goToRecentPage(page: number) {
      const clamped = Math.min(Math.max(1, page), this.recentPageCount)
      if (clamped === this.recentPage && this.recent.length > 0) return
      this.recentPage = clamped
      await this.loadDashboard()
    },
    async setRecentPerPage(perPage: number) {
      if (!PER_PAGE_OPTIONS.includes(perPage as (typeof PER_PAGE_OPTIONS)[number])) return
      if (perPage === this.recentPerPage) return
      this.recentPerPage = perPage
      this.recentPage = 1
      await this.loadDashboard()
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
