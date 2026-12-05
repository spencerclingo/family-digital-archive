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
  await page.route('**/sync/status', route => route.fulfill({ status: 200, contentType: 'application/json', body: '{"status":"idle","started_at":null,"finished_at":null,"processed":0,"synced":0,"failed":0,"last_error":null,"last_sync":null,"highest_uid":1,"email_count":1,"attachment_count":0}' }))
  await page.route('**/emails?page=1&per_page=10', route => route.fulfill({ status: 200, contentType: 'application/json', body: '{"page":1,"per_page":10,"total":1,"emails":[{"id":101,"gmail_uid":"101","gmail_message_id":"<trash@example.com>","subject":"Trash me","sender":"sender@example.com","recipients":"recipient@example.com","forwarded_by":null,"date_sent":"2026-12-01T00:00:00Z","archived_date":"2026-12-01T00:00:00Z","folder":"INBOX","attachment_count":0,"tags":[]}]}' }))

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
  await page.route(/\/search\?.*/, route => route.fulfill({ status: 200, contentType: 'application/json', body: '{"query":"Trash","type":"email","email_total":1,"emails":[{"id":102,"gmail_uid":"102","gmail_message_id":"<search@example.com>","subject":"Trash search result","sender":"sender@example.com","recipients":"recipient@example.com","forwarded_by":null,"date_sent":"2026-12-01T00:00:00Z","archived_date":"2026-12-01T00:00:00Z","folder":"INBOX","attachment_count":0,"tags":[]}]}' }))

  let deleteRequests = 0
  await page.route('**/emails/102', async route => {
    if (route.request().method() === 'DELETE') deleteRequests += 1
    await route.fulfill({ status: 200, contentType: 'application/json', body: '{"status":"trash","id":102}' })
  })

  await page.goto('/')
  await page.getByRole('link', { name: 'Search' }).click()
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
