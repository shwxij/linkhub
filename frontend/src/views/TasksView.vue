<template>
  <div class="page">
    <div class="page-head">
      <div>
        <div class="page-title">任务中心</div>
        <div class="page-sub">下载任务全生命周期管理 · 支持暂停 / 继续 / 取消 / 重试 / 删除</div>
      </div>
      <div class="row">
        <span class="badge" :class="sseConnected ? 'badge-success' : 'badge-muted'">
          {{ sseConnected ? '实时推送已连接' : '轮询模式' }}
        </span>
        <button class="btn btn-sm" :disabled="loading" @click="load()"><span v-if="loading" class="spinner"></span>刷新</button>
      </div>
    </div>

    <div class="card">
      <!-- 状态页签 -->
      <div class="row-between" style="margin-bottom: 12px">
        <div class="tabs">
          <button v-for="t in statusTabs" :key="t.value" class="tab" :class="{ active: filters.status === t.value }" @click="setStatus(t.value)">
            {{ t.label }}
          </button>
        </div>
        <div class="filter-bar">
          <select class="select" v-model="filters.source_type" @change="search(1)">
            <option value="">全部来源</option>
            <option value="bilibili">B站</option>
            <option value="douyin">抖音</option>
            <option value="sph">视频号</option>
            <option value="quark">夸克</option>
            <option value="bt">BT</option>
          </select>
          <input class="input w-search" v-model.trim="filters.q" placeholder="搜索任务号 / 标题 / 链接" @keyup.enter="search(1)" />
          <button class="btn btn-sm" @click="search(1)">查询</button>
          <button class="btn btn-sm" @click="resetFilters">重置</button>
          <div class="dropdown" v-click-outside="() => (exportOpen = false)">
            <button class="btn btn-sm" :disabled="exporting" @click="exportOpen = !exportOpen">
              <span v-if="exporting" class="spinner"></span>
              {{ exporting ? '导出中...' : '导出 ▾' }}
            </button>
            <div v-if="exportOpen" class="dropdown-panel" style="min-width: 170px">
              <button class="dropdown-item" @click="doExport('xlsx')">导出 Excel (.xlsx)</button>
              <button class="dropdown-item" @click="doExport('csv')">导出 CSV (.csv)</button>
            </div>
          </div>
        </div>
      </div>

      <div v-if="errorMsg" class="alert alert-danger" style="margin-bottom: 10px">{{ errorMsg }}</div>

      <DataTable :items="items" :columns="columns" :loading="loading" empty-text="暂无任务数据" icon="📋">
        <template #cell-task_no="{ row }">
          <span class="mono">{{ row.task_no }}</span>
        </template>
        <template #cell-source_type="{ row }">
          <span class="badge" :class="row.source_type === 'bilibili' || row.source_type === 'douyin' || row.source_type === 'sph' ? 'badge-info' : row.source_type === 'quark' ? 'badge-success' : 'badge-warning'">
            {{ SOURCE_LABEL[row.source_type] || row.source_type }}
          </span>
        </template>
        <template #cell-title="{ row }">
          <div class="ellipsis" style="max-width: 240px" :title="row.title || row.source_url">{{ row.title || row.source_url }}</div>
          <div class="dim ellipsis" style="max-width: 240px" :title="row.source_url">{{ row.source_url }}</div>
        </template>
        <template #cell-progress="{ row }">
          <div class="task-progress-cell">
            <div class="row-between" style="font-size: 12px; margin-bottom: 3px">
              <span>{{ Number(row.progress || 0).toFixed(1) }}%</span>
              <span v-if="row.status === 'downloading'" class="muted">{{ fmtSpeed(row.speed) }}</span>
            </div>
            <div class="progress" :class="progressClass(row)">
              <span :style="{ width: progressWidth(row) }"></span>
            </div>
            <div class="task-progress-meta">
              <span>{{ fmtBytes(row.downloaded_size) }} / {{ fmtBytes(row.total_size) }}</span>
            </div>
          </div>
        </template>
        <template #cell-status="{ row }">
          <span class="badge" :class="statusClass(row.status)">{{ row.status_label || statusLabel(row.status) }}</span>
          <div v-if="row.error" class="dim ellipsis" style="max-width: 160px; color: var(--c-danger)" :title="row.error">{{ row.error }}</div>
        </template>
        <template #cell-created_at="{ row }">
          <span class="dim">{{ fmtTime(row.created_at) }}</span>
          <div class="dim">{{ row.created_by }}</div>
        </template>
        <template #cell-actions="{ row }">
          <div class="actions">
            <button class="btn btn-xs" @click="openDetail(row)">详情</button>
            <button v-if="row.status === 'downloading'" class="btn btn-xs" :disabled="acting[row.id]" @click="act(row, 'pause')">暂停</button>
            <button v-if="row.status === 'paused'" class="btn btn-xs" :disabled="acting[row.id]" @click="act(row, 'resume')">继续</button>
            <button v-if="row.status === 'failed'" class="btn btn-xs" :disabled="acting[row.id]" @click="act(row, 'retry')">重试</button>
            <button v-if="['queued', 'downloading', 'paused'].includes(row.status)" class="btn btn-xs btn-danger-ghost" :disabled="acting[row.id]" @click="act(row, 'cancel')">取消</button>
            <button v-if="!['downloading', 'queued', 'parsing'].includes(row.status)" class="btn btn-xs btn-ghost" :disabled="acting[row.id]" @click="remove(row)">删除</button>
          </div>
        </template>
      </DataTable>

      <Pagination :total="total" v-model:page="filters.page" v-model:page-size="filters.page_size" :sizes="[10, 20, 50]" @change="load()" />
    </div>

    <!-- 详情弹窗 -->
    <BaseModal v-model="detailVisible" :title="detail ? `任务详情 · ${detail.task_no}` : '任务详情'" size="lg">
      <div v-if="detailLoading" class="loading-block"><span class="spinner"></span>加载中...</div>
      <div v-else-if="detail">
        <div class="row" style="margin-bottom: 12px">
          <span class="badge" :class="statusClass(detail.status)">{{ detail.status_label || statusLabel(detail.status) }}</span>
          <span class="badge badge-muted">{{ SOURCE_LABEL[detail.source_type] || detail.source_type }}</span>
          <span class="dim">创建人：{{ detail.created_by }} · {{ fmtTime(detail.created_at) }}</span>
        </div>
        <div v-if="detail.error" class="alert alert-danger" style="margin-bottom: 10px; word-break: break-word">
          <div class="row-between" style="gap: 8px; align-items: flex-start">
            <span style="flex: 1">失败原因：{{ friendlyError(detail.error) }}</span>
            <button class="btn btn-xs" type="button" @click="copyError">📋 复制</button>
          </div>
          <div v-if="detail.error !== friendlyError(detail.error)" class="dim mono" style="margin-top: 4px; font-size: 11.5px; word-break: break-all">
            原始信息：{{ detail.error }}
          </div>
        </div>
        <table class="table" style="min-width: 0">
          <tbody>
            <tr><th style="width: 120px">任务号</th><td class="mono">{{ detail.task_no }}</td></tr>
            <tr><th>标题</th><td style="word-break: break-word">{{ detail.title || '-' }}</td></tr>
            <tr><th>原始链接</th><td class="mono" style="word-break: break-all">{{ detail.source_url }}</td></tr>
            <tr><th>文件名</th><td>{{ detail.file_name || '-' }}</td></tr>
            <tr><th>大小 / 已下载</th><td>{{ fmtBytes(detail.total_size) }} / {{ fmtBytes(detail.downloaded_size) }}（{{ Number(detail.progress || 0).toFixed(1) }}%）</td></tr>
            <tr>
              <th>实时速度</th>
              <td>
                <span v-if="detail.status === 'downloading'">{{ fmtSpeed(detail.speed) }}</span>
                <span v-else class="dim">—（仅下载中显示实时速度）</span>
              </td>
            </tr>
            <tr>
              <th>预计剩余（ETA）</th>
              <td>
                <span v-if="detail.status === 'downloading' && detail.eta_seconds">{{ fmtEta(detail.eta_seconds) }}</span>
                <span v-else class="dim">{{ detail.status === 'downloading' ? '计算中（速度或总大小未知）' : '—' }}</span>
              </td>
            </tr>
            <tr>
              <th>队列位置</th>
              <td>
                <span v-if="detail.status === 'queued' && detail.queue_position">
                  第 {{ detail.queue_position }} 位 / 共 {{ detail.queue_total || detail.queue_position }} 个排队任务
                </span>
                <span v-else class="dim">{{ detail.status === 'queued' ? '排队信息计算中' : '—（仅排队中显示）' }}</span>
              </td>
            </tr>
            <tr><th>创建时间</th><td>{{ fmtTime(detail.created_at) }}</td></tr>
            <tr><th>完成时间</th><td>{{ detail.finished_at ? fmtTime(detail.finished_at) : '—' }}</td></tr>
            <tr v-if="detail.file_progress && detail.file_progress.length">
              <th>每文件进度</th>
              <td>
                <div v-for="f in detail.file_progress" :key="f.index" class="fp-row">
                  <div class="row-between" style="font-size: 12px; gap: 8px">
                    <span class="ellipsis" :title="f.name" style="flex: 1">
                      {{ f.selected === false ? '⏭' : f.status === 'completed' ? '✅' : f.status === 'downloading' ? '⬇️' : '⏳' }} {{ f.name || `文件 #${f.index + 1}` }}
                    </span>
                    <span class="dim" style="white-space: nowrap">
                      {{ fmtBytes(f.completed || 0) }} / {{ fmtBytes(f.size || 0) }}
                      <template v-if="f.progress != null"> · {{ Number(f.progress).toFixed(0) }}%</template>
                    </span>
                  </div>
                  <div class="progress" style="height: 5px; margin-top: 3px">
                    <span :style="{ width: (f.done ? 100 : Math.min(100, Number(f.progress || 0))) + '%' }" :class="{ success: f.done, danger: f.status === 'skipped' }"></span>
                  </div>
                </div>
              </td>
            </tr>
            <tr v-if="detail.options && Object.keys(detail.options).length">
              <th>任务参数</th>
              <td><pre class="mono" style="margin: 0; white-space: pre-wrap; word-break: break-all; font-size: 12px">{{ JSON.stringify(detail.options, null, 2) }}</pre></td>
            </tr>
            <tr v-if="detail.files && detail.files.length">
              <th>产出文件</th>
              <td>
                <div v-for="(f, i) in detail.files" :key="i" class="row" style="gap: 6px; margin-bottom: 4px; align-items: center">
                  <span class="ellipsis" :title="f.rel_path" style="flex: 1; min-width: 0">📄 {{ f.name }}</span>
                  <span class="dim" style="white-space: nowrap">{{ fmtBytes(f.size) }}</span>
                  <button
                    v-if="f.id && f.exists"
                    class="btn btn-xs btn-primary"
                    :disabled="downloadingFileId === f.id"
                    @click="downloadOutput(f)"
                  >
                    <span v-if="downloadingFileId === f.id" class="spinner"></span>下载
                  </button>
                  <span v-else-if="f.id" class="badge badge-danger" style="font-size: 10px">文件缺失</span>
                </div>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <template #footer>
        <button class="btn" @click="detailVisible = false">关闭</button>
        <button
          v-if="detail && ['failed', 'cancelled'].includes(detail.status)"
          class="btn btn-primary"
          :disabled="acting[detail.id]"
          @click="act(detail, 'retry')"
        >
          重试任务
        </button>
        <button class="btn btn-primary" @click="load(); refreshDetail()">刷新</button>
      </template>
    </BaseModal>
  </div>
</template>

<script setup>
import { ref, reactive, computed, onMounted, onUnmounted } from 'vue'
import DataTable from '../components/DataTable.vue'
import Pagination from '../components/Pagination.vue'
import BaseModal from '../components/BaseModal.vue'
import { useToastStore } from '../stores/toast'
import { useConfirmStore } from '../stores/confirm'
import { listTasks, getTask, taskAction, deleteTask, downloadRequest, saveBlob, nativeDownload } from '../api'
import { fmtBytes, fmtSpeed, fmtTime, fmtEta, friendlyError, copyText, SOURCE_LABEL, statusLabel, statusClass, percent } from '../utils/format'

const toast = useToastStore()
const confirm = useConfirmStore()

const items = ref([])
const total = ref(0)
const loading = ref(false)
const errorMsg = ref('')
const acting = reactive({})
const exporting = ref(false)
const exportOpen = ref(false)
const sseConnected = ref(false)
const downloadingFileId = ref(null)

const filters = reactive({ status: '', source_type: '', q: '', page: 1, page_size: 10 })

const statusTabs = [
  { label: '全部', value: '' },
  { label: '排队中', value: 'queued' },
  { label: '下载中', value: 'downloading' },
  { label: '已暂停', value: 'paused' },
  { label: '已完成', value: 'completed' },
  { label: '失败', value: 'failed' },
  { label: '已取消', value: 'cancelled' },
]

const columns = [
  { key: 'task_no', label: '任务号', width: '112px' },
  { key: 'source_type', label: '来源', width: '76px' },
  { key: 'title', label: '标题 / 链接' },
  { key: 'progress', label: '进度', width: '170px' },
  { key: 'status', label: '状态', width: '120px' },
  { key: 'created_at', label: '创建时间', width: '130px' },
  { key: 'actions', label: '操作', cls: 'col-actions', width: '190px' },
]

function progressWidth(row) {
  if (row.status === 'completed') return '100%'
  return `${Math.min(100, Number(row.progress || 0))}%`
}
function progressClass(row) {
  if (row.status === 'completed') return 'success'
  if (row.status === 'failed') return 'danger'
  if (row.status === 'downloading') return 'striped'
  if (row.status === 'paused' || row.status === 'cancelled') return 'warning'
  return ''
}

function setStatus(v) {
  filters.status = v
  search(1)
}
function search(p = 1) {
  filters.page = p
  load()
}
function resetFilters() {
  filters.status = ''
  filters.source_type = ''
  filters.q = ''
  filters.page = 1
  load()
}

let pollTimer = null
let sse = null
let detailTimer = null

async function load(silent = false) {
  if (!silent) loading.value = true
  errorMsg.value = ''
  try {
    const d = await listTasks({
      status: filters.status,
      source_type: filters.source_type,
      q: filters.q,
      page: filters.page,
      page_size: filters.page_size,
    })
    items.value = d.items || []
    total.value = d.total || 0
  } catch (e) {
    if (!silent) errorMsg.value = e.message || '加载任务列表失败'
    // 401 由全局处理
  } finally {
    if (!silent) loading.value = false
  }
}

async function act(row, action) {
  const labels = { pause: '暂停', resume: '继续', cancel: '取消', retry: '重试' }
  if (action === 'cancel') {
    const yes = await confirm.ask({
      title: '取消任务',
      message: `确定取消任务 ${row.task_no}？\n取消后将清理该任务未完成的临时文件。`,
      confirmText: '确认取消',
      danger: true,
    })
    if (!yes) return
  }
  if (acting[row.id]) return
  acting[row.id] = true
  try {
    await taskAction(row.id, action)
    toast.ok(`任务 ${row.task_no} 已${labels[action] || action}`)
    await load(true)
    if (detail.value && detail.value.id === row.id) refreshDetail()
  } catch (e) {
    toast.err(e.message || `操作失败`)
  } finally {
    acting[row.id] = false
  }
}

async function remove(row) {
  const yes = await confirm.ask({
    title: '删除任务记录',
    message: `确定删除任务记录 ${row.task_no}？\n仅删除任务记录，已完成的文件仍保留在文件库中。`,
    confirmText: '删除',
    danger: true,
  })
  if (!yes) return
  try {
    await deleteTask(row.id)
    toast.ok('任务记录已删除')
    await load(true)
  } catch (e) {
    toast.err(e.message || '删除失败')
  }
}

// ---- 详情 ----
const detailVisible = ref(false)
const detail = ref(null)
const detailLoading = ref(false)

async function openDetail(row) {
  detailVisible.value = true
  detail.value = null
  await refreshDetail(row.id)
}
async function refreshDetail(id) {
  const tid = id || detail.value?.id
  if (!tid) return
  detailLoading.value = true
  try {
    detail.value = await getTask(tid)
  } catch (e) {
    toast.err(e.message || '加载详情失败')
  } finally {
    detailLoading.value = false
  }
}

async function copyError() {
  if (!detail.value?.error) return
  const ok = await copyText(detail.value.error)
  if (ok) toast.ok('失败原因已复制到剪贴板')
  else toast.warn('复制失败，请手动选择文本复制')
}

async function downloadOutput(f) {
  if (!f?.id || downloadingFileId.value) return
  downloadingFileId.value = f.id
  try {
    // 用浏览器原生下载（走浏览器下载器，大文件不被页面超时中断）
    try {
      await nativeDownload(f.id, f.name)
      toast.ok('已开始下载：' + f.name)
    } catch (e) {
      const { blob, filename } = await downloadRequest(`/api/files/${f.id}/download`)
      saveBlob(blob, filename || f.name)
      toast.ok('开始下载文件')
    }
  } catch (e) {
    toast.err(e.message || '下载失败')
  } finally {
    downloadingFileId.value = null
  }
}

// ---- 导出（严格匹配当前筛选，写操作日志由后端完成） ----
async function doExport(fmt) {
  if (exporting.value) return
  exportOpen.value = false
  exporting.value = true
  try {
    const params = { fmt, status: filters.status, source_type: filters.source_type, q: filters.q }
    const { blob, filename } = await downloadRequest('/api/export/tasks', params)
    saveBlob(blob, filename || `linkhub_tasks.${fmt}`)
    toast.ok('导出成功，已写入操作日志')
  } catch (e) {
    toast.err(e.message || '导出失败')
  } finally {
    exporting.value = false
  }
}

// ---- 实时更新：SSE + 轮询兜底 ----
function startRealtime() {
  // 轮询兜底（5s 静默刷新）
  pollTimer = setInterval(() => {
    if (!document.hidden) {
      load(true)
      if (detailVisible.value && detail.value) refreshDetail(detail.value.id)
    }
  }, 5000)
  // SSE：EventSource 无法携带 Authorization 头，用 fetch 流式读取
  connectSse()
}

let sseAbort = null
async function connectSse() {
  if (!window.fetch || sseAbort) return
  const token = localStorage.getItem('linkhub_token')
  if (!token) return
  sseAbort = new AbortController()
  try {
    const res = await fetch('/api/tasks/sse/events', {
      headers: { Authorization: `Bearer ${token}`, 'X-Auth-Token': token },
      signal: sseAbort.signal,
    })
    if (!res.ok || !res.body) throw new Error('SSE unavailable')
    sseConnected.value = true
    const reader = res.body.getReader()
    const decoder = new TextDecoder()
    let buf = ''
    for (;;) {
      const { done, value } = await reader.read()
      if (done) break
      buf += decoder.decode(value, { stream: true })
      const parts = buf.split('\n\n')
      buf = parts.pop() || ''
      for (const part of parts) {
        if (part.includes('event: tasks') || part.includes('"tasks"')) {
          try {
            const line = part.split('\n').find((l) => l.startsWith('data:'))
            if (line) {
              const payload = JSON.parse(line.slice(5).trim())
              if (Array.isArray(payload.tasks)) applySseTasks(payload.tasks)
            }
          } catch {
            /* 忽略单个事件解析失败 */
          }
        }
      }
    }
  } catch {
    sseConnected.value = false
  }
}

function applySseTasks(tasks) {
  // 仅合并当前页且状态仍存在的任务，避免覆盖筛选结果
  if (!items.value.length) return
  const map = new Map(tasks.map((t) => [t.id, t]))
  let changed = false
  items.value = items.value.map((it) => {
    const updated = map.get(it.id)
    if (updated && updated.status !== it.status) {
      changed = true
      return { ...it, ...updated }
    }
    if (updated && (updated.status === 'downloading' || updated.status === 'queued') && updated.progress !== it.progress) {
      changed = true
      return { ...it, ...updated }
    }
    return it
  })
  if (changed && detail.value) {
    const u = map.get(detail.value.id)
    if (u && (u.status !== detail.value.status || u.progress !== detail.value.progress)) refreshDetail(detail.value.id)
  }
}

// 点击外部关闭导出下拉
const vClickOutside = {
  mounted(el, binding) {
    el.__clickOutside__ = (e) => {
      if (!el.contains(e.target)) binding.value(e)
    }
    document.addEventListener('click', el.__clickOutside__)
  },
  unmounted(el) {
    document.removeEventListener('click', el.__clickOutside__)
  },
}

onMounted(() => {
  load()
  startRealtime()
})

onUnmounted(() => {
  if (pollTimer) clearInterval(pollTimer)
  if (sseAbort) sseAbort.abort()
  if (sse) sse.close()
})
</script>

<style scoped>
.fp-row + .fp-row {
  margin-top: 8px;
  padding-top: 8px;
  border-top: 1px dashed var(--c-border);
}
</style>
