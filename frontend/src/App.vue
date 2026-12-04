<template>
  <div class="min-h-screen bg-slate-50 text-slate-900">
    <header class="border-b border-slate-200 bg-white">
      <nav class="mx-auto flex max-w-6xl items-center justify-between px-4 py-4 sm:px-6">
        <RouterLink to="/" class="font-bold text-slate-950">Family Archive</RouterLink>
        <div class="flex items-center gap-5 text-sm font-semibold">
          <RouterLink to="/" class="text-slate-600 hover:text-sky-700">Dashboard</RouterLink>
          <RouterLink to="/search" class="text-slate-600 hover:text-sky-700">Search</RouterLink>
          <RouterLink to="/settings" class="text-slate-600 hover:text-sky-700">Settings</RouterLink>
          <button v-if="$route.name !== 'login'" type="button" class="text-slate-600 hover:text-sky-700" @click="logout">Logout</button>
        </div>
      </nav>
    </header>
    <div class="mx-auto max-w-6xl px-4 py-8 sm:px-6">
      <RouterView />
    </div>
  </div>
</template>

<script lang="ts">
import { defineComponent } from 'vue'

export default defineComponent({
  name: 'App',
  methods: {
    async logout() {
      await fetch('/auth/logout', { method: 'POST', credentials: 'same-origin' })
      window.location.assign('/login')
    },
  },
})
</script>

<style>
#app {
  font-family: Arial, sans-serif;
  max-width: 960px;
  margin: 2rem auto;
  padding: 1rem;
}
</style>
