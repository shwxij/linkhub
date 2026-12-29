export function fmtBytes(n, digits = 1) {
  const v = Number(n)
  if (!v || v <= 0) return '0 B'
  const units = ['B', 'KB', 'MB', 'GB', 'TB']
  let i = 0
  let x = v
  while (x >= 1024 && i < units.length - 1) {
    x /= 1024
    i += 1
  }
  return `${x.toFixed(i === 0 ? 0 : digits)} ${units[i]}`
}

export function fmtSpeed(bps) {
  const v = Number(bps)
  if (!v || v <= 0) return '—'
  return `${fmtBytes(v)}/s`
}

export function fmtTime(iso, withSec = true) {
  if (!iso) return '—'
  let s = String(iso)
  // 后端返回无时区的 UTC 时间（SQLite naive UTC）
  if (!/[zZ]|[+-]\d{2}:?\d{2}$/.test(s)) s += 'Z'
  const d = new Date(s)
  if (isNaN(d.getTime())) return String(iso).replace('T', ' ').slice(0, 19)
  const p = (n) => String(n).padStart(2, '0')
  const base = `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`
  return withSec ? `${base}:${p(d.getSeconds())}` : base
}

export function fmtDuration(sec) {
  const v = Number(sec)
  if (!v || v <= 0) return '—'
  const h = Math.floor(v / 3600)
  const m = Math.floor((v % 3600) / 60)
  const s = Math.floor(v % 60)
  return h ? `${h}:${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}` : `${m}:${String(s).padStart(2, '0')}`
}

/** 预计剩余时间：秒 → 「约 x 小时 y 分」/「约 x 分 y 秒」/「约 y 秒」 */
export function fmtEta(sec) {
  const v = Number(sec)
  if (!v || v <= 0 || !isFinite(v)) return '—'
  if (v < 60) return `约 ${Math.ceil(v)} 秒`
  if (v < 3600) {
    const m = Math.floor(v / 60)
    const s = Math.floor(v % 60)
    return s ? `约 ${m} 分 ${s} 秒` : `约 ${m} 分钟`
  }
  const h = Math.floor(v / 3600)
  const m = Math.floor((v % 3600) / 60)
  return m ? `约 ${h} 小时 ${m} 分` : `约 ${h} 小时`
}

/** 文件类型（与后端 files.py 的 KIND_EXTS 保持一致） */
export const KIND_EXT = {
  image: ['jpg', 'jpeg', 'png', 'gif', 'webp', 'bmp', 'svg', 'ico', 'avif', 'heic'],
  video: ['mp4', 'mkv', 'avi', 'mov', 'wmv', 'flv', 'webm', 'm4v', 'ts', '3gp', 'rmvb'],
  audio: ['mp3', 'flac', 'wav', 'aac', 'ogg', 'm4a', 'wma', 'opus', 'ape'],
  archive: ['zip', 'rar', '7z', 'tar', 'gz', 'bz2', 'xz', 'iso', 'tgz'],
  doc: ['pdf', 'doc', 'docx', 'xls', 'xlsx', 'ppt', 'pptx', 'txt', 'md', 'csv', 'epub', 'log'],
}
export const FILE_KIND_META = {
  image: { label: '图片', icon: '🖼️', cls: 'badge-info' },
  video: { label: '视频', icon: '🎬', cls: 'badge-warning' },
  audio: { label: '音频', icon: '🎵', cls: 'badge-success' },
  archive: { label: '压缩包', icon: '🗜️', cls: 'badge-muted' },
  doc: { label: '文档', icon: '📄', cls: 'badge-muted' },
  other: { label: '其他', icon: '📦', cls: 'badge-muted' },
}
export function kindOf(name) {
  const n = String(name || '').toLowerCase()
  const ext = n.includes('.') ? n.slice(n.lastIndexOf('.') + 1) : ''
  for (const [k, exts] of Object.entries(KIND_EXT)) {
    if (exts.includes(ext)) return k
  }
  return 'other'
}

/** 把带错误码前缀的原始报错转换为用户能看懂的中文说明（保留原始上下文） */
export function friendlyError(raw) {
  let msg = String(raw || '').trim()
  if (!msg) return '操作失败，请稍后重试'
  // 形如 "[invalid] 分享链接不存在..." 的 code 前缀
  const m = /^\[([a-zA-Z_]+)\]\s*(.*)$/.exec(msg)
  const code = m ? m[1] : ''
  const rest = m ? m[2] : msg
  // 视频号/元宝凭证类错误：直接展示规格要求的明确文案
  if (code === 'auth_required' && /视频号|元宝/.test(rest)) {
    return rest || '视频号解析凭证缺失或已失效，请在设置中更新元宝 Cookie'
  }
  const map = {
    invalid: '链接无效或内容已失效，请确认链接完整可用后重试',
    auth_required: '需要登录凭证：请到「设置」中保存有效的 Cookie（或检查 Cookie 是否已过期）',
    api_changed: '对方平台接口可能已调整，本系统暂无法解析该链接（非网络问题）',
    network: '网络连接失败：请检查本机网络或代理后重试',
    timeout: '请求超时：目标平台响应较慢，请稍后重试',
    quota: '网盘空间不足：请清理网盘空间后重试',
    unsupported: '暂不支持该类型的链接或内容',
    cancelled: '操作已取消',
    not_found: '目标内容不存在或已被删除',
    vip_required: '该内容需要会员权限，本系统不绕过会员限制',
    blocked: '触发目标平台风控校验（抖音分享页返回验证页）：请稍后重试，或在「设置」中配置自己的抖音 Cookie',
    expired: '作品不存在、已删除、私密或链接已失效（需要登录后可见的内容请配置抖音 Cookie）',
    region: '该内容存在区域限制，当前网络出口无法访问',
  }
  let tip = map[code] || ''
  if (!tip) {
    // 无方括号前缀时按关键字兜底
    if (/SESSDATA|登录态|未登录|Cookie 已失效|登录已失效/i.test(rest)) {
      tip = '需要登录凭证：请到「设置」中保存有效的 Cookie（或检查 Cookie 是否已过期）'
    } else if (/getaddrinfo|ENOTFOUND|ECONNREFUSED|ProxyError|Tunnel connection|网络连接/i.test(rest)) {
      tip = '网络连接失败：请检查本机网络或代理后重试'
    } else if (/timeout|timed out|超时/i.test(rest)) {
      tip = '请求超时：目标平台响应较慢，请稍后重试'
    } else if (/接口|api/i.test(rest) && /变化|变更|调整|变动/i.test(rest)) {
      tip = '对方平台接口可能已调整，本系统暂无法解析该链接（非网络问题）'
    }
  }
  if (tip) {
    // 带 code 前缀且有可读补充信息时附在后面，便于排查
    const detail = code && rest && rest !== tip ? rest.slice(0, 160) : ''
    return detail ? `${tip}（原始信息：${detail}）` : tip
  }
  // 已含中文说明的错误，去掉 code 前缀直接展示
  return rest || '操作失败，请稍后重试'
}

export const SOURCE_LABEL = { bilibili: 'B站', quark: '夸克', bt: 'BT', douyin: '抖音', sph: '视频号', mixed: '混合' }
export const SOURCE_ICON = { bilibili: '📺', quark: '☁️', bt: '🧲', douyin: '🎵', sph: '📹', mixed: '🔗' }

export const STATUS_META = {
  pending_parse: { label: '待解析', cls: 'badge-muted' },
  parsing: { label: '解析中', cls: 'badge-info' },
  awaiting_confirm: { label: '待确认', cls: 'badge-warning' },
  queued: { label: '排队中', cls: 'badge-info' },
  downloading: { label: '下载中', cls: 'badge-info' },
  paused: { label: '已暂停', cls: 'badge-warning' },
  completed: { label: '已完成', cls: 'badge-success' },
  failed: { label: '失败', cls: 'badge-danger' },
  cancelled: { label: '已取消', cls: 'badge-muted' },
}

export function statusLabel(s) {
  return STATUS_META[s]?.label || s
}
export function statusClass(s) {
  return STATUS_META[s]?.cls || 'badge-muted'
}

export function copyText(text) {
  if (navigator.clipboard?.writeText) {
    return navigator.clipboard.writeText(text).then(() => true).catch(() => fallbackCopy(text))
  }
  return Promise.resolve(fallbackCopy(text))
}
function fallbackCopy(text) {
  try {
    const ta = document.createElement('textarea')
    ta.value = text
    ta.style.position = 'fixed'
    ta.style.opacity = '0'
    document.body.appendChild(ta)
    ta.select()
    const ok = document.execCommand('copy')
    document.body.removeChild(ta)
    return ok
  } catch {
    return false
  }
}

export function percent(done, total) {
  if (!total || total <= 0) return 0
  return Math.min(100, Math.max(0, (done / total) * 100))
}

/** 为 ECharts 生成随主题变化的颜色 */
export function chartPalette() {
  const dark = document.documentElement.getAttribute('data-theme') === 'dark'
  const css = getComputedStyle(document.documentElement)
  const g = (k, fb) => (css.getPropertyValue(k) || fb).trim()
  return {
    dark,
    text: g('--c-text', dark ? '#e6ecf7' : '#1a2233'),
    text2: g('--c-text-2', '#5b6780'),
    axis: g('--echarts-axis', '#8b96ad'),
    split: g('--echarts-split', '#e8ecf3'),
    tooltipBg: g('--echarts-tooltip-bg', '#fff'),
    tooltipText: g('--echarts-tooltip-text', '#1a2233'),
    series: ['#3b6cff', '#12a67a', '#e08a00', '#e5484d', '#8b5cf6', '#06b6d4', '#ec4899'],
  }
}
