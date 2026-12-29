import axios from 'axios'

const http = axios.create({
  baseURL: '',
  timeout: 120000,
})

let onUnauthorized = null
export function setUnauthorizedHandler(fn) {
  onUnauthorized = fn
}

http.interceptors.request.use((config) => {
  const token = localStorage.getItem('linkhub_token')
  if (token) {
    // X-Auth-Token 为主（部分云网关会改写 Authorization 头），同时保留 Bearer 以兼容本机部署与旧客户端
    config.headers['X-Auth-Token'] = token
    config.headers.Authorization = `Bearer ${token}`
  }
  return config
})

http.interceptors.response.use(
  (res) => {
    // blob 响应（导出/下载）直接返回
    if (res.config.responseType === 'blob') return res
    const body = res.data
    if (body && typeof body === 'object' && 'code' in body) {
      if (body.code === 0) return body
      return Promise.reject(new ApiError(body.msg || '请求失败', body.code, body.data))
    }
    return body
  },
  async (err) => {
    if (err.response) {
      const { status, data } = err.response
      let msg = '请求失败'
      if (data && typeof data === 'object') {
        if (data.msg) msg = data.msg
        else if (data.detail) msg = typeof data.detail === 'string' ? data.detail : '参数错误'
      }
      if (status === 401) {
        // 登录失效
        if (onUnauthorized) onUnauthorized()
        if (!err.config?.url?.includes('/api/auth/login')) {
          return Promise.reject(new ApiError(msg || '登录已失效，请重新登录', 401))
        }
      }
      return Promise.reject(new ApiError(msg, status, data?.data))
    }
    if (err.code === 'ECONNABORTED') return Promise.reject(new ApiError('请求超时，请稍后重试', 0))
    return Promise.reject(new ApiError('网络异常，无法连接服务', 0))
  }
)

export class ApiError extends Error {
  constructor(message, code = -1, data = null) {
    super(message)
    this.code = code
    this.data = data
  }
}

/** 下载文件（带鉴权），返回 { blob, filename } */
export async function downloadRequest(url, params = {}) {
  const res = await http.get(url, { params, responseType: 'blob', timeout: 300000 })
  const blob = res.data
  if (blob && blob.type && blob.type.includes('application/json')) {
    // 后端返回 JSON 错误
    const text = await blob.text()
    try {
      const j = JSON.parse(text)
      throw new ApiError(j.msg || '下载失败', j.code || -1)
    } catch (e) {
      if (e instanceof ApiError) throw e
      throw new ApiError('下载失败', -1)
    }
  }
  const cd = res.headers['content-disposition'] || ''
  let filename = ''
  const m = /filename\*=UTF-8''([^;]+)/i.exec(cd) || /filename="?([^";]+)"?/i.exec(cd)
  if (m) {
    try {
      filename = decodeURIComponent(m[1])
    } catch {
      filename = m[1]
    }
  }
  return { blob, filename }
}

export function saveBlob(blob, filename) {
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = filename || 'download'
  document.body.appendChild(a)
  a.click()
  document.body.removeChild(a)
  setTimeout(() => URL.revokeObjectURL(url), 1500)
}

// ---------------- API ----------------
export const login = (username, password) => http.post('/api/auth/login', { username, password })
export const register = (payload) => http.post('/api/auth/register', payload)
export const logout = () => http.post('/api/auth/logout')
export const getMe = async () => (await http.get('/api/auth/me')).data
export const changePassword = (old_password, new_password) => http.put('/api/auth/password', { old_password, new_password })
export const updateProfile = (nickname) => http.put('/api/auth/profile', { nickname })

export const getEnv = () => http.get('/api/parse/env').then((r) => r.data)
export const extractLinks = (text) => http.post('/api/parse/extract', { text }).then((r) => r.data)
export const parseBilibili = (url) => http.post('/api/parse/bilibili', { url }).then((r) => r.data)
export const parseDouyin = (url) => http.post('/api/parse/douyin', { url }).then((r) => r.data)
export const parseSph = (url) => http.post('/api/parse/sph', { url }).then((r) => r.data)
export const parseQuark = (url) => http.post('/api/parse/quark', { url }).then((r) => r.data)
export const parseBtMetadata = (magnet) => http.post('/api/parse/bt/metadata', { magnet }).then((r) => r.data)
export const cancelBtMetadata = (gid) => http.post('/api/parse/bt/cancel_metadata', { gid })
export const uploadTorrent = (file, onProgress) => {
  const fd = new FormData()
  fd.append('file', file)
  return http
    .post('/api/parse/bt/torrent', fd, {
      headers: { 'Content-Type': 'multipart/form-data' },
      timeout: 120000,
      onUploadProgress: onProgress,
    })
    .then((r) => r.data)
}
export const confirmParse = (list) => http.post('/api/parse/confirm', list)
export const getParseHistory = () => http.get('/api/parse/history').then((r) => r.data)

export const listTasks = (params) => http.get('/api/tasks', { params }).then((r) => r.data)
export const getTask = (id) => http.get(`/api/tasks/${id}`).then((r) => r.data)
export const taskAction = (id, action) => http.post(`/api/tasks/${id}/action`, { action })
export const deleteTask = (id) => http.delete(`/api/tasks/${id}`)
export const purgeExpiredTasks = (days) => http.post('/api/tasks/purge-expired', days ? { days } : {}).then((r) => r.data)

export const listFiles = (params) => http.get('/api/files', { params }).then((r) => r.data)
export const deleteFile = (id) => http.delete(`/api/files/${id}`)
export const batchDeleteFiles = (ids) => http.post('/api/files/batch-delete', { ids }).then((r) => r.data)
export const previewFileRequest = (id) => downloadRequest(`/api/files/${id}/preview`)
export const createDownloadTicket = (id) => http.post(`/api/files/${id}/ticket`).then((r) => r.data)

/** 浏览器原生下载：先领取短时票据，再用隐藏 <a download> 触发浏览器自带下载器（不走 XHR，支持大文件/断点/不被页面超时打断）。 */
export function nativeDownload(id, fallbackName = '') {
  const a = document.createElement('a')
  return createDownloadTicket(id).then((d) => {
    a.href = d.url
    a.download = fallbackName || ''
    a.rel = 'noopener'
    a.style.display = 'none'
    document.body.appendChild(a)
    a.click()
    setTimeout(() => {
      document.body.removeChild(a)
    }, 800)
    return d
  })
}

export const listOps = (params) => http.get('/api/logs/ops', { params }).then((r) => r.data)
export const opModules = () => http.get('/api/logs/ops/modules').then((r) => r.data)
export const listLoginLogs = (params) => http.get('/api/logs/login', { params }).then((r) => r.data)
export const listParses = (params) => http.get('/api/logs/parses', { params }).then((r) => r.data)

export const getSettings = () => http.get('/api/settings').then((r) => r.data)
export const updateSettings = (payload) => http.put('/api/settings', payload)
export const clearCookie = (kind) => http.delete(`/api/settings/cookie/${kind}`)

export const listNotifications = (params) => http.get('/api/notifications', { params }).then((r) => r.data)
export const markNotificationsRead = (ids = []) => http.post('/api/notifications/read', { ids })

export const getDashboard = () => http.get('/api/dashboard').then((r) => r.data)

export const listUsers = (params) => http.get('/api/users', { params }).then((r) => r.data)
export const createUser = (payload) => http.post('/api/users', payload)
export const updateUser = (id, payload) => http.put(`/api/users/${id}`, payload)
export const deleteUser = (id) => http.delete(`/api/users/${id}`)
export const resetUserPassword = (id, new_password) => http.put(`/api/users/${id}/reset_password`, { new_password })

export function exportUrl(kind, params) {
  // kind: tasks | parses | ops | login_logs
  return { url: `/api/export/${kind}`, params }
}

export default http
