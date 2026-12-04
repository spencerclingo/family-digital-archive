<template>
  <main class="mx-auto max-w-md rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
    <h1 class="text-2xl font-bold text-slate-950">Family Archive Login</h1>
    <p class="mt-2 text-sm text-slate-600">Enter the shared family password.</p>
    <form class="mt-6 space-y-4" @submit.prevent="login">
      <label class="block text-sm font-semibold text-slate-700">
        Password
        <input v-model="password" type="password" autocomplete="current-password" required
          class="mt-2 w-full rounded-lg border border-slate-300 px-3 py-2" />
      </label>
      <p v-if="error" class="text-sm text-red-700" role="alert">{{ error }}</p>
      <button type="submit" :disabled="loading"
        class="w-full rounded-lg bg-sky-700 px-4 py-2 font-semibold text-white disabled:opacity-50">
        {{ loading ? 'Signing in...' : 'Sign in' }}
      </button>
    </form>
  </main>
</template>

<script setup lang="ts">
import { ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'

const password = ref('')
const error = ref('')
const loading = ref(false)
const router = useRouter()
const route = useRoute()

async function login() {
  loading.value = true
  error.value = ''
  try {
    const response = await fetch('/auth/login', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      credentials: 'same-origin',
      body: JSON.stringify({ password: password.value }),
    })
    if (!response.ok) {
      const contentType = response.headers.get('content-type') || ''
      if (contentType.includes('application/json')) {
        const body = await response.json()
        throw new Error(body.detail || 'Login failed')
      }
      throw new Error(await response.text() || 'Login failed')
    }
    const redirect = typeof route.query.redirect === 'string' ? route.query.redirect : '/'
    await router.replace(redirect)
  } catch (err) {
    error.value = err instanceof Error ? err.message : 'Login failed'
  } finally {
    loading.value = false
  }
}
</script>
