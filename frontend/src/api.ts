const API_BASE = (import.meta.env.VITE_API_BASE_URL || '').replace(/\/$/, '')

export function apiUrl(path: string): string {
  if (API_BASE) return `${API_BASE}${path}`
  return path
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(apiUrl(path), {
    ...init,
    credentials: 'same-origin',
  })
  if (response.status === 401 && typeof window !== 'undefined') {
    window.location.assign(`/login?redirect=${encodeURIComponent(window.location.pathname + window.location.search)}`)
  }
  if (!response.ok) {
    const body = await response.text()
    throw new Error(body || `Request failed with status ${response.status}`)
  }
  return response.json() as Promise<T>
}

export const api = {
  stats: () => request('/stats'),
  syncStatus: () => request('/sync/status'),
  triggerSync: () => request('/sync', { method: 'POST' }),
  emails: (params: URLSearchParams) => request(`/emails?${params}`),
  email: (id: number) => request(`/emails/${id}`),
  attachmentDetails: (id: number) => request(`/attachments/${id}/details`),
  search: (params: URLSearchParams) => request(`/search?${params}`),
  tags: () => request('/tags'),
  createTag: (name: string, emailIds?: number[]) => request('/tags', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ name, email_ids: emailIds ?? [] }),
  }),
  removeTag: (emailId: number, tagName: string) => request(`/emails/${emailId}/tags/${encodeURIComponent(tagName)}`, { method: 'DELETE' }),
  reprocessAttachments: () => request('/attachments/reprocess', { method: 'POST' }),
  trash: () => request('/emails/trash'),
  deleteEmail: (id: number) => request(`/emails/${id}`, {
    method: 'DELETE',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ confirm: 'DELETE' }),
  }),
  restoreEmail: (id: number) => request(`/emails/${id}/restore`, { method: 'POST' }),
  permanentlyDeleteEmail: (id: number) => request(`/emails/${id}/forever`, {
    method: 'DELETE',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ confirm: 'DELETE FOREVER' }),
  }),
  resetDatabase: (confirm: string) => request('/admin/reset-database', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ confirm }),
  }),
  listBackups: () => request('/backup'),
  createBackup: () => request('/backup', { method: 'POST' }),
  verifyBackup: (backupPath: string) => request('/backup/verify', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ backup_path: backupPath }),
  }),
  restoreBackup: (backupPath: string) => request('/backup/restore', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ backup_path: backupPath }),
  }),
}
