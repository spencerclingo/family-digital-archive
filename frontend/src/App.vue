<template>
  <div class="min-h-screen bg-slate-50 text-slate-900">
    <header class="border-b border-slate-200 bg-white">
      <nav class="mx-auto flex max-w-6xl items-center justify-between px-4 py-4 sm:px-6">
        <RouterLink to="/" class="font-bold text-slate-950">Family Archive</RouterLink>
        <div class="flex items-center gap-5 text-sm font-semibold">
          <RouterLink to="/" class="text-slate-600 hover:text-sky-700">Dashboard</RouterLink>
          <RouterLink to="/search" class="text-slate-600 hover:text-sky-700">Search</RouterLink>
          <div class="relative">
            <button type="button" class="text-slate-600 hover:text-sky-700" aria-haspopup="menu" :aria-expanded="settingsOpen" @click="settingsOpen = !settingsOpen">Settings ▾</button>
            <div v-if="settingsOpen" class="absolute right-0 mt-2 w-44 rounded-lg border border-slate-200 bg-white py-1 shadow-lg" role="menu">
              <RouterLink to="/settings" class="block px-4 py-2 text-slate-700 hover:bg-slate-50" role="menuitem" @click="settingsOpen=false">Maintenance</RouterLink>
            </div>
          </div>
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
import { defineComponent, ref } from 'vue'

export default defineComponent({
  name: 'App',
  setup() {
    const settingsOpen = ref(false)
    return { settingsOpen }
  },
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
