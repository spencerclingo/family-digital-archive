import { test, expect } from '@playwright/test'

test('redirects unauthenticated visitors to login', async ({ page }) => {
  await page.goto('/')
  await expect(page).toHaveURL(/\/login/)
  await expect(page.getByRole('heading', { name: 'Family Archive Login' })).toBeVisible()
})

test('shows a login error for an invalid password', async ({ page }) => {
  await page.goto('/login')
  await page.getByLabel('Password').fill('invalid-password')
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page.getByRole('alert')).toBeVisible()
})

test('maintenance reset confirmation is hidden until Settings is opened', async ({ page }) => {
  await page.goto('/login')
  await expect(page.getByRole('button', { name: 'Drop database and re-sync' })).not.toBeVisible()
})

test('cancelling the reset modal sends no reset request', async ({ page }) => {
  await page.route('**/auth/session', route => route.fulfill({ status: 200, contentType: 'application/json', body: '{"authenticated":true}' }))
  await page.route('**/emails/trash', route => route.fulfill({ status: 200, contentType: 'application/json', body: '{"emails":[]}' }))
  // Settings also lists backups on mount; an unmocked GET /backup hits the
  // real backend, 401s, and the app redirects to /login mid-test.
  await page.route('**/backup', route => route.fulfill({ status: 200, contentType: 'application/json', body: '{"backups":[]}' }))
  let resetRequests = 0
  await page.route('**/admin/reset-database', async route => {
    resetRequests += 1
    await route.fulfill({ status: 200, contentType: 'application/json', body: '{"status":"reset"}' })
  })

  await page.goto('/settings')
  await page.getByRole('button', { name: 'Drop database and re-sync' }).click()
  await expect(page.getByRole('dialog')).toBeVisible()
  await page.getByRole('button', { name: 'Cancel' }).click()
  await expect(page.getByRole('dialog')).not.toBeVisible()
  expect(resetRequests).toBe(0)
})

test('dashboard trash cancellation sends no delete request', async ({ page }) => {
  await page.route('**/auth/session', route => route.fulfill({ status: 200, contentType: 'application/json', body: '{"authenticated":true}' }))
  await page.route('**/stats', route => route.fulfill({ status: 200, contentType: 'application/json', body: '{"total_emails":1,"total_attachments":0,"total_tags":0,"storage_bytes":0,"storage_human":"0.0 MB","last_sync":null}' }))
  await page.route('**/sync/status', route => route.fulfill({ status: 200, contentType: 'application/json', body: '{"status":"idle","started_at":null,"finished_at":null,"processed":0,"synced":0,"failed":0,"last_error":null,"last_sync":null,"highest_uid":101,"email_count":1,"attachment_count":0}' }))
  await page.route('**/emails*', route => route.fulfill({ status: 200, contentType: 'application/json', body: '{"page":1,"per_page":10,"total":1,"emails":[{"id":101,"gmail_uid":"101","gmail_message_id":"<tag@example.com>","subject":"Tag me","sender":"sender@example.com","recipients":"recipient@example.com","forwarded_by":null,"date_sent":"2026-12-01T00:00:00Z","archived_date":"2026-12-01T00:00:00Z","folder":"INBOX","attachment_count":0,"tags":[]}]}' }))

  let deleteRequests = 0
  await page.route('**/emails/101', async route => {
    if (route.request().method() === 'DELETE') deleteRequests += 1
    await route.fulfill({ status: 200, contentType: 'application/json', body: '{"status":"trash","id":101}' })
  })

  await page.goto('/')
  await page.getByRole('button', { name: 'Trash' }).click()
  await expect(page.getByRole('dialog')).toBeVisible()
  await page.getByRole('button', { name: 'Cancel' }).click()
  expect(deleteRequests).toBe(0)
})

test('dashboard paginates and per-page selector shows all emails', async ({ page }) => {
  await page.route('**/auth/session', route => route.fulfill({ status: 200, contentType: 'application/json', body: '{"authenticated":true}' }))
  await page.route('**/stats', route => route.fulfill({ status: 200, contentType: 'application/json', body: '{"total_emails":13,"total_attachments":0,"total_tags":0,"storage_bytes":0,"storage_human":"0.0 MB","last_sync":null}' }))
  await page.route('**/sync/status', route => route.fulfill({ status: 200, contentType: 'application/json', body: '{"status":"idle","started_at":null,"finished_at":null,"processed":0,"synced":0,"failed":0,"last_error":null,"last_sync":null,"highest_uid":13,"email_count":13,"attachment_count":0}' }))
  await page.route('**/emails*', async route => {
    const url = new URL(route.request().url())
    const pageNum = Number(url.searchParams.get('page') ?? '1')
    const perPage = Number(url.searchParams.get('per_page') ?? '10')
    const all = Array.from({ length: 13 }, (_, i) => ({
      id: i + 1, gmail_uid: String(i + 1), gmail_message_id: `<email${i + 1}@example.com>`,
      subject: `Email ${i + 1}`, sender: 'sender@example.com', recipients: 'recipient@example.com',
      forwarded_by: null, date_sent: '2026-12-01T00:00:00Z', archived_date: '2026-12-01T00:00:00Z',
      folder: 'INBOX', attachment_count: 0, tags: [],
    }))
    const start = (pageNum - 1) * perPage
    const emails = all.slice(start, start + perPage)
    await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ page: pageNum, per_page: perPage, total: 13, emails }) })
  })

  await page.goto('/')
  await expect(page.getByText('Email 1', { exact: true })).toBeVisible()
  await expect(page.getByText('Email 10', { exact: true })).toBeVisible()
  await expect(page.getByText('Email 11', { exact: true })).not.toBeVisible()
  await expect(page.getByText('Page 1 of 2')).toBeVisible()

  await page.getByRole('button', { name: 'Next' }).click()
  await expect(page.getByText('Email 11', { exact: true })).toBeVisible()
  await expect(page.getByText('Email 1', { exact: true })).not.toBeVisible()
  await expect(page.getByText('Page 2 of 2')).toBeVisible()

  await page.getByLabel('Emails per page').selectOption('50')
  await expect(page.getByText('Email 1', { exact: true })).toBeVisible()
  await expect(page.getByText('Email 13', { exact: true })).toBeVisible()
  await expect(page.getByText('Page 1 of 1')).toBeVisible()
})

test('search trash cancellation sends no delete request', async ({ page }) => {
  await page.route('**/auth/session', route => route.fulfill({ status: 200, contentType: 'application/json', body: '{"authenticated":true}' }))
  // Search loads GET /tags on mount; an unmocked call hits the real backend,
  // 401s, and the app redirects to /login mid-test.
  await page.route('**/tags', route => route.fulfill({ status: 200, contentType: 'application/json', body: '{"tags":[]}' }))
  await page.route(/\/search\?.*/, route => route.fulfill({ status: 200, contentType: 'application/json', body: '{"query":"Trash","type":"email","email_total":1,"emails":[{"id":102,"gmail_uid":"102","gmail_message_id":"<search@example.com>","subject":"Trash search result","sender":"sender@example.com","recipients":"recipient@example.com","forwarded_by":null,"date_sent":"2026-12-01T00:00:00Z","archived_date":"2026-12-01T00:00:00Z","folder":"INBOX","attachment_count":0,"tags":[]}]}' }))

  let deleteRequests = 0
  await page.route('**/emails/102', async route => {
    if (route.request().method() === 'DELETE') deleteRequests += 1
    await route.fulfill({ status: 200, contentType: 'application/json', body: '{"status":"trash","id":102}' })
  })

  await page.goto('/')
  await page.getByRole('link', { name: 'Search' }).click()
  await expect(page).toHaveURL(/\/search$/)
  await page.getByRole('searchbox').fill('Trash')
  await page.waitForTimeout(500)
  await page.getByRole('button', { name: 'Trash' }).click()
  await expect(page.getByRole('dialog')).toBeVisible()
  await page.getByRole('button', { name: 'Cancel' }).click()
  expect(deleteRequests).toBe(0)
})

test('settings backup section lists backups, verifies, and restores without a restart', async ({ page }) => {
  await page.route('**/auth/session', route => route.fulfill({ status: 200, contentType: 'application/json', body: '{"authenticated":true}' }))
  await page.route('**/emails/trash', route => route.fulfill({ status: 200, contentType: 'application/json', body: '{"emails":[]}' }))
  await page.route('**/backup', route => route.fulfill({ status: 200, contentType: 'application/json', body: '{"backups":[{"name":"backup-20261204-213807.tar.gz.enc","backup_path":"/archive/backups/backup-20261204-213807.tar.gz.enc","size_bytes":1234567,"modified":"2026-12-04T21:38:07+00:00"}]}' }))
  await page.route('**/stats', route => route.fulfill({ status: 200, contentType: 'application/json', body: '{"total_emails":13,"total_attachments":3,"total_tags":0,"storage_bytes":0,"storage_human":"0.0 MB","last_sync":null}' }))
  await page.route('**/sync/status', route => route.fulfill({ status: 200, contentType: 'application/json', body: '{"status":"idle","started_at":null,"finished_at":null,"processed":0,"synced":0,"failed":0,"last_error":null,"last_sync":null,"highest_uid":13,"email_count":13,"attachment_count":3}' }))
  await page.route('**/emails?page=1&per_page=10', route => route.fulfill({ status: 200, contentType: 'application/json', body: '{"page":1,"per_page":10,"total":13,"emails":[]}' }))

  let verifyRequests = 0
  await page.route('**/backup/verify', async route => {
    verifyRequests += 1
    await route.fulfill({ status: 200, contentType: 'application/json', body: '{"status":"ok","encrypted":true,"algorithm":"Fernet","members":["database/archive.db"]}' })
  })
  let restoreRequests = 0
  await page.route('**/backup/restore', async route => {
    restoreRequests += 1
    await route.fulfill({ status: 200, contentType: 'application/json', body: '{"status":"restored","encrypted":true,"members":["database/archive.db"],"snapshot":"/archive/backups/pre-restore-abc/archive.db","restart_required":false,"highest_uid":13}' })
  })

  await page.goto('/settings')
  await expect(page.getByText('backup-20261204-213807.tar.gz.enc')).toBeVisible()

  await page.getByRole('button', { name: 'Verify' }).click()
  await expect(page.getByText('Verified — 1 files, backup is intact.')).toBeVisible()
  expect(verifyRequests).toBe(1)

  await page.getByRole('button', { name: 'Restore' }).click()
  await expect(page.getByRole('dialog')).toBeVisible()
  await expect(page.getByText(/No restart is needed/)).toBeVisible()
  await expect(page.getByText(/A snapshot of the current database is taken first/)).toBeVisible()

  await page.getByRole('button', { name: 'Restore this backup' }).click()
  await expect(page.getByText(/Restored from backup-20261204-213807/)).toBeVisible()
  await expect(page.getByText(/No restart needed/)).toBeVisible()
  expect(restoreRequests).toBe(1)
})

test('settings backup section creates a backup and refreshes the list', async ({ page }) => {
  await page.route('**/auth/session', route => route.fulfill({ status: 200, contentType: 'application/json', body: '{"authenticated":true}' }))
  await page.route('**/emails/trash', route => route.fulfill({ status: 200, contentType: 'application/json', body: '{"emails":[]}' }))
  const created = { name: 'backup-20261205-123400.tar.gz.enc', backup_path: '/archive/backups/backup-20261205-123400.tar.gz.enc', size_bytes: 1234567, modified: '2026-12-05T12:34:00+00:00' }
  let createRequests = 0
  let createdBackup = false
  await page.route('**/backup', async route => {
    if (route.request().method() === 'POST') {
      createRequests += 1
      createdBackup = true
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ status: 'ok', encrypted: true, algorithm: 'Fernet', backup_path: created.backup_path, file_name: created.name }) })
    } else {
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ backups: createdBackup ? [created] : [] }) })
    }
  })

  await page.goto('/settings')
  await expect(page.getByText('No backups yet.')).toBeVisible()

  await page.getByRole('button', { name: 'Create backup' }).click()
  await expect(page.getByText(`Backup created — ${created.name}.`)).toBeVisible()
  // The name appears twice: in the confirmation message and in the refreshed list.
  await expect(page.getByText(created.name)).toHaveCount(2)
  expect(createRequests).toBe(1)
})

test('search tag filter is a dropdown populated from GET /tags', async ({ page }) => {
  await page.route('**/auth/session', route => route.fulfill({ status: 200, contentType: 'application/json', body: '{"authenticated":true}' }))
  // The test goes to '/' first, so the Dashboard's stats/sync/emails calls
  // need mocks too — unmocked they hit the real backend, 401, and redirect.
  await page.route('**/stats', route => route.fulfill({ status: 200, contentType: 'application/json', body: '{"total_emails":1,"total_attachments":0,"total_tags":0,"storage_bytes":0,"storage_human":"0.0 MB","last_sync":null}' }))
  await page.route('**/sync/status', route => route.fulfill({ status: 200, contentType: 'application/json', body: '{"status":"idle","started_at":null,"finished_at":null,"processed":0,"synced":0,"failed":0,"last_error":null,"last_sync":null,"highest_uid":101,"email_count":1,"attachment_count":0}' }))
  await page.route(/\/emails\?page=1&per_page=10$/, route => route.fulfill({ status: 200, contentType: 'application/json', body: '{"page":1,"per_page":10,"total":1,"emails":[{"id":101,"gmail_uid":"101","gmail_message_id":"<tag@example.com>","subject":"Tag me","sender":"sender@example.com","recipients":"recipient@example.com","forwarded_by":null,"date_sent":"2026-12-01T00:00:00Z","archived_date":"2026-12-01T00:00:00Z","folder":"INBOX","attachment_count":0,"tags":[]}]}' }))
  await page.route('**/tags', route => route.fulfill({ status: 200, contentType: 'application/json', body: '{"tags":[{"id":1,"name":"Family","email_count":3},{"id":2,"name":"Bills","email_count":1}]}' }))
  let searchUrl = ''
  await page.route(/\/search\?.*/, async route => {
    searchUrl = route.request().url()
    await route.fulfill({ status: 200, contentType: 'application/json', body: '{"query":"test","type":"email","email_total":0,"emails":[]}' })
  })

  await page.goto('/')
  await page.getByRole('link', { name: 'Search' }).click()
  const tagSelect = page.getByLabel('Tag')
  await expect(tagSelect).toBeVisible()
  await expect(tagSelect.locator('option', { hasText: 'Family (3)' })).toHaveCount(1)
  await expect(tagSelect.locator('option', { hasText: 'Bills (1)' })).toHaveCount(1)

  await tagSelect.selectOption('Family')
  await page.getByRole('searchbox').fill('test')
  await page.getByRole('button', { name: 'Search', exact: true }).click()
  await expect(page.getByText('No matching emails.')).toBeVisible()
  expect(new URL(searchUrl).searchParams.get('tag')).toBe('Family')
})

test('search with only a tag filter runs without any text', async ({ page }) => {
  await page.route('**/auth/session', route => route.fulfill({ status: 200, contentType: 'application/json', body: '{"authenticated":true}' }))
  await page.route('**/stats', route => route.fulfill({ status: 200, contentType: 'application/json', body: '{"total_emails":1,"total_attachments":0,"total_tags":0,"storage_bytes":0,"storage_human":"0.0 MB","last_sync":null}' }))
  await page.route('**/sync/status', route => route.fulfill({ status: 200, contentType: 'application/json', body: '{"status":"idle","started_at":null,"finished_at":null,"processed":0,"synced":0,"failed":0,"last_error":null,"last_sync":null,"highest_uid":101,"email_count":1,"attachment_count":0}' }))
  await page.route(/\/emails\?page=1&per_page=10$/, route => route.fulfill({ status: 200, contentType: 'application/json', body: '{"page":1,"per_page":10,"total":1,"emails":[{"id":101,"gmail_uid":"101","gmail_message_id":"<tag@example.com>","subject":"Tag me","sender":"sender@example.com","recipients":"recipient@example.com","forwarded_by":null,"date_sent":"2026-12-01T00:00:00Z","archived_date":"2026-12-01T00:00:00Z","folder":"INBOX","attachment_count":0,"tags":[]}]}' }))
  await page.route('**/tags', route => route.fulfill({ status: 200, contentType: 'application/json', body: '{"tags":[{"id":1,"name":"Family","email_count":3}]}' }))
  let searchUrl = ''
  await page.route(/\/search\?.*/, async route => {
    searchUrl = route.request().url()
    const params = new URL(searchUrl).searchParams
    const tagged = params.get('tag') === 'Family'
    await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ query: params.get('q') || '', type: params.get('search_type'), email_total: tagged ? 1 : 0, emails: tagged ? [{ id: 101, gmail_uid: '101', gmail_message_id: '<tag@example.com>', subject: 'Tagged email', sender: 'sender@example.com', recipients: 'recipient@example.com', forwarded_by: null, date_sent: '2026-12-01T00:00:00Z', archived_date: '2026-12-01T00:00:00Z', folder: 'INBOX', attachment_count: 0, tags: ['Family'] }] : [], attachment_total: 0, attachments: [] }) })
  })

  await page.goto('/')
  await page.getByRole('link', { name: 'Search' }).click()
  await page.getByLabel('Tag').selectOption('Family')
  // No text typed at all — the search still runs on the filter alone.
  await page.getByRole('button', { name: 'Search', exact: true }).click()
  await expect(page.getByText('Tagged email')).toBeVisible()
  const params = new URL(searchUrl).searchParams
  expect(params.get('tag')).toBe('Family')
  expect(params.has('q')).toBe(false)
})

test('email view adds an existing tag and creates a new one', async ({ page }) => {
  await page.route(/\/auth\/session$/, route => route.fulfill({ status: 200, contentType: 'application/json', body: '{"authenticated":true}' }))
  await page.route('**/stats', route => route.fulfill({ status: 200, contentType: 'application/json', body: '{"total_emails":1,"total_attachments":0,"total_tags":0,"storage_bytes":0,"storage_human":"0.0 MB","last_sync":null}' }))
  await page.route('**/sync/status', route => route.fulfill({ status: 200, contentType: 'application/json', body: '{"status":"idle","started_at":null,"finished_at":null,"processed":0,"synced":0,"failed":0,"last_error":null,"last_sync":null,"highest_uid":101,"email_count":1,"attachment_count":0}' }))
  await page.route(/\/emails\?page=1&per_page=10$/, route => route.fulfill({ status: 200, contentType: 'application/json', body: '{"page":1,"per_page":10,"total":1,"emails":[{"id":101,"gmail_uid":"101","gmail_message_id":"<tag@example.com>","subject":"Tag me","sender":"sender@example.com","recipients":"recipient@example.com","forwarded_by":null,"date_sent":"2026-12-01T00:00:00Z","archived_date":"2026-12-01T00:00:00Z","folder":"INBOX","attachment_count":0,"tags":[]}]}' }))

  let appliedTags: string[] = []
  const emailBody = () => JSON.stringify({ id: 101, gmail_uid: '101', gmail_message_id: '<tag@example.com>', subject: 'Tag me', sender: 'sender@example.com', recipients: 'recipient@example.com', forwarded_by: null, date_sent: '2026-12-01T00:00:00Z', archived_date: '2026-12-01T00:00:00Z', folder: 'INBOX', attachment_count: 0, tags: appliedTags, body_text: 'Hello', body_html: null, eml_path: '/archive/emails/101.eml.gz', hash: 'abc', attachments: [] })
  await page.route('**/emails/101', route => route.fulfill({ status: 200, contentType: 'application/json', body: emailBody() }))
  const createdTags: string[] = []
  await page.route('**/tags', async route => {
    if (route.request().method() === 'POST') {
      const body = route.request().postDataJSON() as { name: string; email_ids: number[] }
      createdTags.push(body.name)
      appliedTags = [...appliedTags, body.name]
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ id: createdTags.length, name: body.name, email_ids: body.email_ids }) })
    } else {
      await route.fulfill({ status: 200, contentType: 'application/json', body: '{"tags":[{"id":1,"name":"Family","email_count":0},{"id":2,"name":"Bills","email_count":0}]}' })
    }
  })
  await page.route(/\/emails\/101\/tags\//, async route => {
    const name = decodeURIComponent(route.request().url().split('/tags/')[1])
    appliedTags = appliedTags.filter((tag) => tag !== name)
    await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ status: 'removed', id: 101, tag: name, tags: appliedTags }) })
  })

  await page.goto('/')
  await page.getByRole('link', { name: 'Tag me' }).click()
  await expect(page.getByText('Tag me')).toBeVisible()

  await page.getByLabel('Add an existing tag').selectOption('Family')
  await page.getByRole('button', { name: 'Add tag' }).click()
  await expect(page.getByText('Added tag “Family”.')).toBeVisible()
  // The chip also contains its × remove button, so its text is "Family×" —
  // match the chip element, not the exact text.
  const familyChip = page.locator('span.rounded-full', { hasText: 'Family' })
  await expect(familyChip).toHaveCount(1)
  expect(createdTags).toEqual(['Family'])

  await page.getByLabel('New tag name').fill('Receipts')
  await page.getByRole('button', { name: 'Create tag' }).click()
  await expect(page.getByText('Added tag “Receipts”.')).toBeVisible()
  expect(createdTags).toEqual(['Family', 'Receipts'])

  await page.getByRole('button', { name: 'Remove tag Family' }).click()
  await expect(page.getByText('Removed tag “Family”.')).toBeVisible()
  await expect(familyChip).toHaveCount(0)
  // Family is offered again in the add-tag dropdown once it is removed.
  await expect(page.getByLabel('Add an existing tag').locator('option', { hasText: 'Family (0)' })).toHaveCount(1)
})

test('settings reprocess attachments button reports how many were processed', async ({ page }) => {
  await page.route('**/auth/session', route => route.fulfill({ status: 200, contentType: 'application/json', body: '{"authenticated":true}' }))
  await page.route('**/emails/trash', route => route.fulfill({ status: 200, contentType: 'application/json', body: '{"emails":[]}' }))
  await page.route('**/backup', route => route.fulfill({ status: 200, contentType: 'application/json', body: '{"backups":[]}' }))
  let reprocessRequests = 0
  await page.route('**/attachments/reprocess', async route => {
    reprocessRequests += 1
    await route.fulfill({ status: 200, contentType: 'application/json', body: '{"status":"ok","result":{"processed":2}}' })
  })

  await page.goto('/settings')
  await page.getByRole('button', { name: 'Reprocess attachments' }).click()
  await expect(page.getByText('Reprocessed 2 attachments.')).toBeVisible()
  expect(reprocessRequests).toBe(1)
})
