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
