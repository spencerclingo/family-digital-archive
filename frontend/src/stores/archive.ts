import { defineStore } from 'pinia'

export interface ArchiveStats {
  total_emails: number
  total_attachments: number
  total_tags: number
  storage_human: string
  last_sync: string | null
}

// Minimal store for the Phase 6 dashboard; views will fill this in.
export const useArchiveStore = defineStore('archive', {
  state: () => ({
    stats: null as ArchiveStats | null,
    loading: false,
    error: null as string | null,
  }),
  actions: {
    async loadStats() {
      this.loading = true
      this.error = null
      try {
        const base = import.meta.env.VITE_API_BASE_URL ?? 'http://localhost:8000'
        const res = await fetch(`${base}/stats`)
        if (!res.ok) throw new Error(`Stats request failed: ${res.status}`)
        this.stats = (await res.json()) as ArchiveStats
      } catch (err) {
        this.error = err instanceof Error ? err.message : String(err)
      } finally {
        this.loading = false
      }
    },
  },
})
