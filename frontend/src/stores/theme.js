import { defineStore } from 'pinia'

const LS_THEME = 'linkhub_theme'

function applyTheme(theme) {
  const root = document.documentElement
  if (theme === 'dark') root.setAttribute('data-theme', 'dark')
  else root.removeAttribute('data-theme')
}

export const useThemeStore = defineStore('theme', {
  state: () => ({
    theme: localStorage.getItem(LS_THEME) || 'light',
  }),
  getters: {
    isDark: (s) => s.theme === 'dark',
  },
  actions: {
    init() {
      applyTheme(this.theme)
    },
    setTheme(t) {
      this.theme = t === 'dark' ? 'dark' : 'light'
      localStorage.setItem(LS_THEME, this.theme)
      applyTheme(this.theme)
    },
    toggle() {
      this.setTheme(this.theme === 'dark' ? 'light' : 'dark')
    },
  },
})
