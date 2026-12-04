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
