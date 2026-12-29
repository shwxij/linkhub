<template>
  <div class="toast-wrap">
    <div
      v-for="t in store.items"
      :key="t.id"
      class="toast"
      :class="t.type"
      role="alert"
      @click="store.remove(t.id)"
    >
      <span class="toast-icon">{{ icons[t.type] || 'ℹ' }}</span>
      <span class="grow">{{ t.message }}</span>
    </div>
  </div>
</template>

<script setup>
import { useToastStore } from '../stores/toast'
const store = useToastStore()
const icons = { success: '✔', error: '✕', warning: '▲', info: 'ℹ' }
</script>
