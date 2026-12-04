export interface ArchiveStats {
  total_emails: number
  total_attachments: number
  total_tags: number
  storage_bytes: number
  storage_human: string
  last_sync: string | null
}

export interface SyncStatus {
  status: 'idle' | 'running' | 'error'
  started_at: string | null
  finished_at: string | null
  processed: number
  synced: number
  failed: number
  last_error: string | null
  last_sync: string | null
  highest_uid: number
  email_count: number
  attachment_count: number
}

export interface TagSummary {
  id: number
  name: string
  email_count: number
}

export interface AttachmentSummary {
  id: number
  filename: string
  extension: string
  mime_type: string
  size: number
  sha256: string
  thumbnail_path: string | null
  extracted_text: string | null
  email_id: number
  download_url: string
}

export interface EmailSummary {
  id: number
  gmail_uid: string
  gmail_message_id: string
  subject: string | null
  sender: string | null
  recipients: string | null
  forwarded_by: string | null
  date_sent: string | null
  archived_date: string | null
  folder: string | null
  attachment_count: number
  tags: string[]
}

export interface EmailDetail extends EmailSummary {
  body_text: string | null
  body_html: string | null
  eml_path: string
  hash: string
  attachments: AttachmentSummary[]
}

export interface EmailPage {
  page: number
  per_page: number
  total: number
  emails: EmailSummary[]
}

export interface SearchResponse {
  query: string
  type: 'all' | 'email' | 'attachment'
  email_total?: number
  attachment_total?: number
  emails?: EmailSummary[]
  attachments?: AttachmentSummary[]
}
