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
  await page.route('**/emails?page=1&per_page=8', route => route.fulfill({ status: 200, contentType: 'application/json', body: '{"page":1,"per_page":8,"total":1,"emails":[{"id":101,"gmail_uid":"101","gmail_message_id":"<trash@example.com>","subject":"Trash me","sender":"sender@example.com","recipients":"recipient@example.com","forwarded_by":null,"date_sent":"2026-12-01T00:00:00Z","archived_date":"2026-12-01T00:00:00Z","folder":"INBOX","attachment_count":0,"tags":[]}]}' }))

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
