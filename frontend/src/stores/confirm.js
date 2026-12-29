import { defineStore } from 'pinia'

let seq = 0

export const useConfirmStore = defineStore('confirm', {
  state: () => ({ item: null }),
  actions: {
    /**
     * 打开确认框，返回 Promise<boolean>
     * opts: { title, message, confirmText, cancelText, danger }
     */
    ask(opts = {}) {
      return new Promise((resolve) => {
        seq += 1
        this.item = {
          id: seq,
          title: opts.title || '请确认',
          message: opts.message || '',
          confirmText: opts.confirmText || '确认',
          cancelText: opts.cancelText || '取消',
          danger: !!opts.danger,
          resolve,
        }
      })
    },
    close(result) {
      if (this.item) {
        const r = this.item.resolve
        this.item = null
        r(result)
      }
    },
  },
})
