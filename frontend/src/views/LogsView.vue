<template>
  <div class="page">
    <div class="page-head">
      <div>
        <div class="page-title">日志</div>
        <div class="page-sub">操作日志 · 登录日志 · 解析记录 · 只增不删 · 支持筛选、分页、详情与导出</div>
      </div>
      <div class="row">
        <span class="badge badge-muted">{{ isAdmin ? '管理员视图：全部日志' : '仅显示本人的日志' }}</span>
        <button class="btn btn-sm" :disabled="loading" @click="load()"><span v-if="loading" class="spinner"></span>刷新</button>
      </div>
    </div>

    <div class="card">
      <div class="row-between" style="margin-bottom: 12px">
        <div class="tabs">
          <button class="tab" :class="{ active: tab === 'ops' }" @click="switchTab('ops')">操作日志</button>
          <button class="tab" :class="{ active: tab === 'login' }" @click="switchTab('login')">登录日志</button>
          <button class="tab" :class="{ active: tab === 'parses' }" @click="switchTab('parses')">解析记录</button>
        </div>
        <div class="filter-bar">
          <template v-if="tab === 'ops'">
            <select class="select" v-model="filters.module" @change="search(1)">
              <option value="">全部模块</option>
              <option v-for="m in modules" :key="m" :value="m">{{ m }}</option>
            </select>
            <select class="select" v-model="filters.result" @change="search(1)">
              <option value="">全部结果</option>
              <option value="success">成功</option>
              <option value="failure">失败</option>
            </select>
            <input class="input w-search" v-model.trim="filters.q" placeholder="搜索操作人 / 对象 / 摘要" @keyup.enter="search(1)" />
          </template>
          <template v-else-if="tab === 'login'">
            <select class="select" v-model="filters.success" @change="search(1)">
              <option value="">全部结果</option>
              <option value="true">成功</option>
              <option value="false">失败</option>
            </select>
            <input class="input w-search" v-model.trim="filters.username" placeholder="搜索用户名" @keyup.enter="search(1)" />
          </template>
          <template v-else>
            <select class="select" v-model="filters.source_type" @change="search(1)">
              <option value="">全部类型</option>
              <option value="mixed">文本提取</option>
              <option value="bilibili">B站</option>
              <option value="douyin">抖音</option>
              <option value="sph">视频号</option>
              <option value="quark">夸克</option>
              <option value="bt">BT</option>
            </select>
            <input class="input w-search" v-model.trim="filters.q" placeholder="搜索原始输入 / 记录 ID" @keyup.enter="search(1)" />
          </template>
          <input class="input" type="date" v-model="filters.start" style="min-width: 130px" title="开始日期" @change="search(1)" />
          <input class="input" type="date" v-model="filters.end" style="min-width: 130px" title="结束日期" @change="search(1)" />
          <button class="btn btn-sm" @click="search(1)">查询</button>
          <button class="btn btn-sm" @click="resetFilters">重置</button>
          <div class="dropdown" v-click-outside="() => (exportOpen = false)">
            <button class="btn btn-sm" :disabled="exporting" @click="exportOpen = !exportOpen">
              <span v-if="exporting" class="spinner"></span>{{ exporting ? '导出中...' : '导出 ▾' }}
            </button>
            <div v-if="exportOpen" class="dropdown-panel" style="min-width: 170px">
              <button class="dropdown-item" @click="doExport('xlsx')">导出 Excel (.xlsx)</button>
              <button class="dropdown-item" @click="doExport('csv')">导出 CSV (.csv)</button>
            </div>
          </div>
        </div>
      </div>

      <div v-if="errorMsg" class="alert alert-danger" style="margin-bottom: 10px">{{ errorMsg }}</div>

      <!-- 操作日志 -->
      <DataTable v-if="tab === 'ops'" :items="items" :columns="opColumns" :loading="loading" empty-text="暂无操作日志" icon="📜">
        <template #cell-time="{ row }"><span class="dim">{{ fmtTime(row.time) }}</span></template>
        <template #cell-username="{ row }">
          <span>{{ row.username }}</span>
          <div class="dim mono">{{ row.ip || '-' }}</div>
        </template>
        <template #cell-module="{ row }"><span class="badge badge-muted">{{ row.module }}</span></template>
        <template #cell-action="{ row }"><span class="mono">{{ row.action }}</span></template>
        <template #cell-object="{ row }"><span class="ellipsis" style="max-width: 150px; display: inline-block" :title="row.object">{{ row.object || '-' }}</span></template>
        <template #cell-result="{ row }">
          <span class="badge" :class="row.result === 'success' ? 'badge-success' : 'badge-danger'">{{ row.result === 'success' ? '成功' : '失败' }}</span>
        </template>
        <template #cell-detail="{ row }">
          <span class="ellipsis" style="max-width: 220px; display: inline-block; display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; white-space: normal" :title="row.detail">{{ row.detail || '-' }}</span>
        </template>
        <template #cell-actions="{ row }">
          <button class="btn btn-xs" @click="openDetail(row)">详情</button>
        </template>
      </DataTable>

      <!-- 登录日志 -->
      <DataTable v-else-if="tab === 'login'" :items="items" :columns="loginColumns" :loading="loading" empty-text="暂无登录日志" icon="🔐">
        <template #cell-time="{ row }"><span class="dim">{{ fmtTime(row.time) }}</span></template>
        <template #cell-success="{ row }">
          <span class="badge" :class="row.success ? 'badge-success' : 'badge-danger'">{{ row.success ? '成功' : '失败' }}</span>
        </template>
        <template #cell-ip="{ row }"><span class="mono">{{ row.ip || '-' }}</span></template>
        <template #cell-user_agent="{ row }">
          <span class="ellipsis" style="max-width: 260px; display: inline-block" :title="row.user_agent">{{ row.user_agent || '-' }}</span>
        </template>
        <template #cell-message="{ row }">{{ row.message || '-' }}</template>
        <template #cell-actions="{ row }">
          <button class="btn btn-xs" @click="openDetail(row)">详情</button>
        </template>
      </DataTable>

      <!-- 解析记录 -->
      <DataTable v-else :items="items" :columns="parseColumns" :loading="loading" empty-text="暂无解析记录" icon="🔍">
        <template #cell-time="{ row }"><span class="dim">{{ fmtTime(row.time) }}</span></template>
        <template #cell-id="{ row }"><span class="mono" style="white-space: nowrap">{{ row.id }}</span></template>
        <template #cell-source_type="{ row }"><span class="badge badge-muted">{{ SOURCE_LABEL[row.source_type] || row.source_type }}</span></template>
        <template #cell-counts="{ row }">
          <span class="mono">{{ row.links_found }} / {{ row.links_valid }} / {{ row.links_unknown }}</span>
        </template>
        <template #cell-raw_input="{ row }">
          <span class="ellipsis" style="max-width: 320px; display: inline-block" :title="row.raw_input">{{ row.raw_input || '-' }}</span>
        </template>
        <template #cell-username="{ row }"><span>{{ row.username || '-' }}</span></template>
        <template #cell-actions="{ row }">
          <button class="btn btn-xs" @click="openDetail(row)">详情</button>
        </template>
      </DataTable>

      <Pagination :total="total" v-model:page="filters.page" v-model:page-size="filters.page_size" :sizes="[10, 20, 50, 100]" @change="load()" />
    </div>

    <!-- 详情弹窗 -->
    <BaseModal v-model="detailVisible" :title="detailTitle">
      <table v-if="detail" class="table" style="min-width: 0">
        <tbody>
          <tr v-for="(v, k) in detailFields" :key="k">
            <th style="width: 120px">{{ v.label }}</th>
            <td style="word-break: break-word; white-space: pre-wrap">{{ v.value }}</td>
          </tr>
        </tbody>
      </table>
      <template #footer>
        <button class="btn" @click="detailVisible = false">关闭</button>
      </template>
    </BaseModal>
  </div>
</template>

<script setup>
import { ref, reactive, computed, onMounted } from 'vue'
import DataTable from '../components/DataTable.vue'
import Pagination from '../components/Pagination.vue'
import BaseModal from '../components/BaseModal.vue'
import { useToastStore } from '../stores/toast'
import { useAuthStore } from '../stores/auth'
import { listOps, opModules, listLoginLogs, listParses, downloadRequest, saveBlob } from '../api'
import { fmtTime } from '../utils/format'

const toast = useToastStore()
const auth = useAuthStore()
const isAdmin = computed(() => auth.isAdmin)

const tab = ref('ops')
const items = ref([])
const total = ref(0)
const loading = ref(false)
const errorMsg = ref('')
const modules = ref([])
const exporting = ref(false)
const exportOpen = ref(false)

const SOURCE_LABEL = { mixed: '文本提取', bilibili: 'B站', douyin: '抖音', sph: '视频号', quark: '夸克', bt: 'BT' }

const filters = reactive({
  module: '',
  result: '',
  source_type: '',
  q: '',
  success: '',
  username: '',
  start: '',
  end: '',
  page: 1,
  page_size: 10,
})

const opColumns = [
  { key: 'time', label: '时间', width: '150px' },
  { key: 'username', label: '操作人 / IP', width: '130px' },
  { key: 'module', label: '模块', width: '86px' },
  { key: 'action', label: '动作', width: '110px' },
  { key: 'object', label: '对象', width: '140px' },
  { key: 'result', label: '结果', width: '70px' },
  { key: 'detail', label: '变更摘要' },
  { key: 'actions', label: '操作', width: '70px' },
]
const loginColumns = [
  { key: 'time', label: '时间', width: '150px' },
  { key: 'username', label: '用户名', width: '120px' },
  { key: 'success', label: '结果', width: '72px' },
  { key: 'ip', label: 'IP', width: '120px' },
  { key: 'user_agent', label: 'User-Agent' },
  { key: 'message', label: '消息', width: '150px' },
  { key: 'actions', label: '操作', width: '70px' },
]

const parseColumns = [
  { key: 'time', label: '时间', width: '150px' },
  { key: 'id', label: '记录 ID', width: '150px' },
  { key: 'source_type', label: '类型', width: '86px' },
  { key: 'counts', label: '发现 / 有效 / 未知', width: '150px' },
  { key: 'raw_input', label: '原始输入' },
  { key: 'username', label: '创建人', width: '100px' },
  { key: 'actions', label: '操作', width: '70px' },
]

const detailVisible = ref(false)
const detail = ref(null)
const detailTitle = computed(() => ({ ops: '操作日志详情', login: '登录日志详情', parses: '解析记录详情' }[tab.value] || '详情'))

const detailFields = computed(() => {
  if (!detail.value) return []
  if (tab.value === 'parses') {
    const r = detail.value
    return [
      { label: '时间', value: fmtTime(r.time) },
      { label: '记录 ID', value: r.id },
      { label: '类型', value: SOURCE_LABEL[r.source_type] || r.source_type },
      { label: '创建人', value: r.username || '-' },
      { label: '发现链接数', value: String(r.links_found ?? 0) },
      { label: '有效链接数', value: String(r.links_valid ?? 0) },
      { label: '未知链接数', value: String(r.links_unknown ?? 0) },
      { label: '原始输入', value: r.raw_input || '-' },
      { label: '结果摘要', value: r.result || '-' },
    ]
  }
  if (tab.value === 'ops') {
    const r = detail.value
    return [
      { label: '时间', value: fmtTime(r.time) },
      { label: '操作人', value: r.username },
      { label: 'IP', value: r.ip || '-' },
      { label: 'User-Agent', value: r.user_agent || '-' },
      { label: '模块', value: r.module },
      { label: '动作', value: r.action },
      { label: '对象', value: r.object || '-' },
      { label: '结果', value: r.result === 'success' ? '成功' : '失败' },
      { label: '变更摘要', value: r.detail || '-' },
    ]
  }
  const r = detail.value
  return [
    { label: '时间', value: fmtTime(r.time) },
    { label: '用户名', value: r.username },
    { label: '结果', value: r.success ? '成功' : '失败' },
    { label: 'IP', value: r.ip || '-' },
    { label: 'User-Agent', value: r.user_agent || '-' },
    { label: '消息', value: r.message || '-' },
  ]
})

function switchTab(t) {
  tab.value = t
  filters.page = 1
  filters.start = ''
  filters.end = ''
  load()
}

function search(p = 1) {
  filters.page = p
  load()
}
function resetFilters() {
  Object.assign(filters, { module: '', result: '', source_type: '', q: '', success: '', username: '', start: '', end: '', page: 1 })
  load()
}

function dateRangeParams() {
  const p = {}
  if (filters.start) p.start = filters.start
  if (filters.end) {
    // 结束日期包含当天：以 23:59:59 作为上界
    p.end = filters.end.length === 10 ? `${filters.end}T23:59:59` : filters.end
  }
  return p
}

function currentParams() {
  const base = { page: filters.page, page_size: filters.page_size, ...dateRangeParams() }
  if (tab.value === 'ops') {
    return { ...base, module: filters.module, result: filters.result, q: filters.q }
  }
  if (tab.value === 'parses') {
    return { ...base, source_type: filters.source_type, q: filters.q }
  }
  return { ...base, username: filters.username, success: filters.success }
}

async function load() {
  loading.value = true
  errorMsg.value = ''
  try {
    const p = currentParams()
    let d
    if (tab.value === 'ops') d = await listOps(p)
    else if (tab.value === 'parses') d = await listParses(p)
    else d = await listLoginLogs(p)
    items.value = d.items || []
    total.value = d.total || 0
  } catch (e) {
    errorMsg.value = e.message || '加载日志失败'
  } finally {
    loading.value = false
  }
}

async function doExport(fmt) {
  if (exporting.value) return
  exportOpen.value = false
  exporting.value = true
  try {
    let url, params
    const range = dateRangeParams()
    if (tab.value === 'ops') {
      url = '/api/export/ops'
      params = { fmt, module: filters.module, result: filters.result, q: filters.q, ...range }
    } else if (tab.value === 'parses') {
      url = '/api/export/parses'
      params = { fmt, source_type: filters.source_type, q: filters.q, ...range }
    } else {
      url = '/api/export/login_logs'
      params = { fmt, username: filters.username, success: filters.success, ...range }
    }
    const { blob, filename } = await downloadRequest(url, params)
    saveBlob(blob, filename || `linkhub_logs.${fmt}`)
    toast.ok('导出成功，已写入操作日志')
  } catch (e) {
    toast.err(e.message || '导出失败')
  } finally {
    exporting.value = false
  }
}

function openDetail(row) {
  detail.value = row
  detailVisible.value = true
}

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

onMounted(async () => {
  load()
  try {
    modules.value = await opModules()
  } catch {
    /* ignore */
  }
})
</script>
