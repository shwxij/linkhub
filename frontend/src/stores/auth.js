import { defineStore } from 'pinia'

const LS_KEY = 'linkhub_token'
const LS_USER = 'linkhub_user'

export const useAuthStore = defineStore('auth', {
  state: () => ({
    token: localStorage.getItem(LS_KEY) || '',
    user: JSON.parse(localStorage.getItem(LS_USER) || 'null'),
    checked: false,
  }),
  getters: {
    isLogin: (s) => !!s.token,
    isAdmin: (s) => s.user?.role === 'super_admin',
    displayName: (s) => s.user?.nickname || s.user?.username || '',
  },
  actions: {
    setAuth(token, user) {
      this.token = token || ''
      this.user = user || null
      if (token) localStorage.setItem(LS_KEY, token)
      else localStorage.removeItem(LS_KEY)
      if (user) localStorage.setItem(LS_USER, JSON.stringify(user))
      else localStorage.removeItem(LS_USER)
    },
    clear() {
      this.token = ''
      this.user = null
      localStorage.removeItem(LS_KEY)
      localStorage.removeItem(LS_USER)
    },
    async fetchMe() {
      const { getMe } = await import('../api/index.js')
      const me = await getMe()
      this.user = me
      localStorage.setItem(LS_USER, JSON.stringify(me))
      this.checked = true
      return me
    },
  },
})
