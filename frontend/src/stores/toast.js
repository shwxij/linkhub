import { defineStore } from 'pinia'

let seq = 0

export const useToastStore = defineStore('toast', {
  state: () => ({ items: [] }),
  actions: {
    push(message, type = 'info', duration = 3000) {
      const id = ++seq
      this.items.push({ id, message, type })
      if (duration > 0) {
        setTimeout(() => this.remove(id), duration)
      }
      return id
    },
    ok(message) {
      return this.push(message, 'success')
    },
    err(message) {
      return this.push(message, 'error', 4500)
    },
    warn(message) {
      return this.push(message, 'warning', 3500)
    },
    info(message) {
      return this.push(message, 'info')
    },
    remove(id) {
      this.items = this.items.filter((t) => t.id !== id)
    },
  },
})
