<template>
  <div class="page">
    <div class="page-head">
      <div>
        <div class="page-title">文件库</div>
        <div class="page-sub">
          已完成任务产出文件 · 当前筛选共 {{ total }} 个，占用 {{ fmtBytes(usage) }}（{{ isAdmin ? '全局' : '仅本人' }}）
        </div>
      </div>
      <div class="row">
        <button class="btn btn-sm" :disabled="loading" @click="load()"><span v-if="loading" class="spinner"></span>刷新</button>
      </div>
    </div>

    <!-- 存储占用统计 -->
    <div v-if="stats && (stats.scope_total || 0) > 0" class="card">
      <div class="card-title">
        存储占用统计
        <span class="card-sub">{{ isAdmin ? '全局' : '仅本人' }}可见范围 · 共 {{ stats.scope_total ?? 0 }} 个文件，合计 {{ fmtBytes(stats.scope_size || 0) }}</span>
      </div>
      <div class="stats-grid">
        <div class="stats-block">
          <div class="stats-block-title">按文件类型</div>
          <div v-for="k in stats.by_kind || []" :key="k.kind" class="stats-row">
            <span class="stats-name">{{ FILE_KIND_META[k.kind]?.icon || '📦' }} {{ k.label || FILE_KIND_META[k.kind]?.label || k.kind }}</span>
            <div class="stats-bar">
              <span :style="{ width: pctOf(k.size, stats.scope_size) }"></span>
            </div>
            <span class="dim stats-val">{{ k.count }} 个 · {{ fmtBytes(k.size) }}</span>
          </div>
          <div v-if="!(stats.by_kind || []).length" class="dim">暂无数据</div>
        </div>
        <div class="stats-block">
          <div class="stats-block-title">按来源</div>
          <div v-for="s in stats.by_source || []" :key="s.source_type" class="stats-row">
            <span class="stats-name">{{ SOURCE_ICON[s.source_type] || '📄' }} {{ SOURCE_LABEL[s.source_type] || s.source_type }}</span>
            <div class="stats-bar">
              <span :style="{ width: pctOf(s.size, stats.scope_size) }"></span>
            </div>
            <span class="dim stats-val">{{ s.count }} 个 · {{ fmtBytes(s.size) }}</span>
          </div>
          <div v-if="!(stats.by_source || []).length" class="dim">暂无数据</div>
        </div>
      </div>
    </div>

    <div class="card">
      <div class="row-between" style="margin-bottom: 12px; flex-wrap: wrap; gap: 8px">
        <div class="filter-bar">
          <select class="select" v-model="filters.source_type" @change="search(1)">
            <option value="">全部来源</option>
            <option value="bilibili">B站</option>
            <option value="douyin">抖音</option>
            <option value="sph">视频号</option>
            <option value="quark">夸克</option>
            <option value="bt">BT</option>
          </select>
          <select class="select" v-model="filters.kind" @change="search(1)">
            <option value="">全部类型</option>
            <option v-for="(m, k) in FILE_KIND_META" :key="k" :value="k">{{ m.icon }} {{ m.label }}</option>
          </select>
          <select class="select" v-model="sizePreset" @change="onSizePreset">
            <option value="">全部大小</option>
            <option value="lt10m">小于 10 MB</option>
            <option value="10m100m">10 MB - 100 MB</option>
            <option value="100m1g">100 MB - 1 GB</option>
            <option value="gt1g">大于 1 GB</option>
            <option value="custom">自定义范围</option>
          </select>
          <template v-if="sizePreset === 'custom'">
            <input class="input" type="number" min="0" style="width: 110px" v-model.number="sizeCustom.minMb" placeholder="最小 MB" />
            <span class="dim">~</span>
            <input class="input" type="number" min="0" style="width: 110px" v-model.number="sizeCustom.maxMb" placeholder="最大 MB" />
            <button class="btn btn-sm" @click="search(1)">应用</button>
          </template>
          <input class="input w-search" v-model.trim="filters.q" placeholder="搜索文件名 / 相对路径" @keyup.enter="search(1)" />
          <button class="btn btn-sm" @click="search(1)">查询</button>
          <button class="btn btn-sm" @click="resetFilters">重置</button>
        </div>
        <div class="row">
          <span v-if="selectedIds.length" class="dim">已选 {{ selectedIds.length }} 个</span>
          <button class="btn btn-sm btn-danger-ghost" :disabled="!selectedIds.length || batchDeleting" @click="batchRemove">
            <span v-if="batchDeleting" class="spinner"></span>{{ batchDeleting ? '删除中...' : `批量删除（${selectedIds.length}）` }}
          </button>
        </div>
      </div>

      <div v-if="errorMsg" class="alert alert-danger" style="margin-bottom: 10px">{{ errorMsg }}</div>

      <DataTable
        :items="items"
        :columns="columns"
        :loading="loading"
        empty-text="暂无文件，完成任务后自动入库"
        icon="📁"
        selectable
        :selected="selectedIds"
        @update:selected="(v) => (selectedIds = v)"
      >
        <template #cell-name="{ row }">
          <div class="row" style="gap: 6px; flex-wrap: nowrap">
            <span>{{ SOURCE_ICON[row.source_type] || '📄' }}</span>
            <span class="ellipsis" style="max-width: 260px" :title="row.name">{{ row.name }}</span>
            <span v-if="!row.exists" class="badge badge-danger" style="font-size: 10px">文件缺失</span>
          </div>
          <div class="dim mono ellipsis" style="max-width: 300px" :title="row.rel_path">{{ row.rel_path }}</div>
        </template>
        <template #cell-kind="{ row }">
          <span class="badge" :class="FILE_KIND_META[row.kind]?.cls || 'badge-muted'">
            {{ FILE_KIND_META[row.kind]?.icon || '📦' }} {{ row.kind_label || FILE_KIND_META[row.kind]?.label || '其他' }}
          </span>
        </template>
        <template #cell-source_type="{ row }">
          <span class="badge badge-muted">{{ SOURCE_LABEL[row.source_type] || row.source_type }}</span>
        </template>
        <template #cell-size="{ row }">{{ fmtBytes(row.size) }}</template>
        <template #cell-created_at="{ row }">
          <span class="dim">{{ fmtTime(row.created_at) }}</span>
          <div class="dim">{{ row.created_by }}</div>
        </template>
        <template #cell-actions="{ row }">
          <div class="actions">
            <button
              v-if="row.previewable || row.kind === 'image' || row.kind === 'video' || row.kind === 'audio'"
              class="btn btn-xs"
              :disabled="!row.exists || previewing[row.id]"
              @click="openPreview(row)"
            >
              <span v-if="previewing[row.id]" class="spinner"></span>预览
            </button>
            <button class="btn btn-xs btn-primary" :disabled="!row.exists || downloading[row.id]" @click="download(row)">
              <span v-if="downloading[row.id]" class="spinner"></span>{{ downloading[row.id] ? '下载中' : '下载' }}
            </button>
            <button class="btn btn-xs" title="复制文件绝对路径" @click="copyPath(row)">复制路径</button>
            <button class="btn btn-xs btn-danger-ghost" :disabled="removing[row.id]" @click="remove(row)">删除</button>
          </div>
        </template>
      </DataTable>

      <Pagination :total="total" v-model:page="filters.page" v-model:page-size="filters.page_size" :sizes="[10, 20, 50]" @change="load()" />
    </div>

    <!-- 预览弹窗 -->
    <BaseModal v-model="previewVisible" :title="preview ? `预览 · ${preview.name}` : '预览'" size="lg" @close="closePreview">
      <div v-if="previewLoading" class="loading-block"><span class="spinner"></span>加载预览...</div>
      <div v-else-if="previewError" class="alert alert-danger">{{ previewError }}</div>
      <div v-else-if="preview && previewUrl" style="text-align: center">
        <img v-if="preview.kind === 'image'" :src="previewUrl" :alt="preview.name" style="max-width: 100%; max-height: 68vh; border-radius: 8px" />
        <video v-else-if="preview.kind === 'video'" :src="previewUrl" controls autoplay style="max-width: 100%; max-height: 68vh; border-radius: 8px; background: #000"></video>
        <audio v-else-if="preview.kind === 'audio'" :src="previewUrl" controls style="width: 100%"></audio>
        <div v-else class="dim">该文件类型不支持在线预览，请下载后查看。</div>
        <div class="dim" style="margin-top: 8px; font-size: 12px">
          {{ preview.kind_label }} · {{ fmtBytes(preview.size) }} · {{ preview.rel_path }}
        </div>
      </div>
      <template #footer>
        <button class="btn" @click="previewVisible = false">关闭</button>
        <button v-if="preview" class="btn btn-primary" :disabled="!preview.exists" @click="download(preview)">下载文件</button>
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
import { useAuthStore } from '../stores/auth'
import { listFiles, deleteFile, batchDeleteFiles, downloadRequest, saveBlob, previewFileRequest, nativeDownload } from '../api'
import { fmtBytes, fmtTime, copyText, SOURCE_LABEL, SOURCE_ICON, FILE_KIND_META } from '../utils/format'

const toast = useToastStore()
const confirm = useConfirmStore()
const auth = useAuthStore()
const isAdmin = computed(() => auth.isAdmin)

const items = ref([])
const total = ref(0)
const usage = ref(0)
const stats = ref(null)
const loading = ref(false)
const errorMsg = ref('')
const downloading = reactive({})
const removing = reactive({})
const previewing = reactive({})
const selectedIds = ref([])
const batchDeleting = ref(false)
const sizePreset = ref('')
const sizeCustom = reactive({ minMb: null, maxMb: null })
const filters = reactive({ source_type: '', kind: '', q: '', page: 1, page_size: 10 })

const columns = [
  { key: 'name', label: '文件名 / 存储路径' },
  { key: 'kind', label: '类型', width: '92px' },
  { key: 'source_type', label: '来源', width: '76px' },
  { key: 'size', label: '大小', width: '92px' },
  { key: 'created_at', label: '入库时间', width: '140px' },
  { key: 'actions', label: '操作', cls: 'col-actions', width: '258px' },
]

function pctOf(part, whole) {
  if (!whole || whole <= 0) return '0%'
  return `${Math.max(1, Math.min(100, (Number(part || 0) / whole) * 100)).toFixed(1)}%`
}

function currentSizeRange() {
  const MB = 1024 * 1024
  switch (sizePreset.value) {
    case 'lt10m':
      return { max: 10 * MB }
    case '10m100m':
      return { min: 10 * MB, max: 100 * MB }
    case '100m1g':
      return { min: 100 * MB, max: 1024 * MB }
    case 'gt1g':
      return { min: 1024 * MB }
    case 'custom': {
      const r = {}
      if (sizeCustom.minMb !== null && sizeCustom.minMb !== '' && !isNaN(sizeCustom.minMb)) r.min = Math.max(0, Number(sizeCustom.minMb)) * MB
      if (sizeCustom.maxMb !== null && sizeCustom.maxMb !== '' && !isNaN(sizeCustom.maxMb)) r.max = Math.max(0, Number(sizeCustom.maxMb)) * MB
      return r
    }
    default:
      return {}
  }
}

function search(p = 1) {
  filters.page = p
  load()
}
function onSizePreset() {
  if (sizePreset.value !== 'custom') search(1)
}
function resetFilters() {
  filters.source_type = ''
  filters.kind = ''
  filters.q = ''
  sizePreset.value = ''
  sizeCustom.minMb = null
  sizeCustom.maxMb = null
  filters.page = 1
  selectedIds.value = []
  load()
}

async function load() {
  loading.value = true
  errorMsg.value = ''
  try {
    const params = {
      source_type: filters.source_type,
      kind: filters.kind,
      q: filters.q,
      page: filters.page,
      page_size: filters.page_size,
    }
    const r = currentSizeRange()
    if (r.min !== undefined) params.min_size = Math.round(r.min)
    if (r.max !== undefined) params.max_size = Math.round(r.max)
    const d = await listFiles(params)
    items.value = d.items || []
    total.value = d.total || 0
    usage.value = d.usage || 0
    stats.value = d.stats || null
    // 清理已不在当前列表中的选中项
    const visible = new Set(items.value.map((x) => x.id))
    selectedIds.value = selectedIds.value.filter((id) => visible.has(id))
  } catch (e) {
    errorMsg.value = e.message || '加载文件列表失败'
  } finally {
    loading.value = false
  }
}

async function download(row) {
  if (downloading[row.id]) return
  downloading[row.id] = true
  try {
    // 点击即用浏览器原生下载（走浏览器下载器，大文件不占内存、不被超时中断）；失败再回退到 Blob 方式
    try {
      await nativeDownload(row.id, row.name)
      toast.ok('已开始下载：' + row.name)
    } catch (e) {
      const { blob, filename } = await downloadRequest(`/api/files/${row.id}/download`)
      saveBlob(blob, filename || row.name)
      toast.ok('开始下载文件')
    }
  } catch (e) {
    toast.err(e.message || '下载失败')
  } finally {
    downloading[row.id] = false
  }
}

async function copyPath(row) {
  const ok = await copyText(row.abs_path || row.rel_path || '')
  if (ok) toast.ok('文件路径已复制到剪贴板')
  else toast.warn('复制失败，请手动复制：' + (row.rel_path || ''))
}

async function remove(row) {
  const yes = await confirm.ask({
    title: '删除文件',
    message: `确定删除文件「${row.name}」？\n将同时从磁盘删除该文件，且不可恢复。`,
    confirmText: '删除',
    danger: true,
  })
  if (!yes) return
  if (removing[row.id]) return
  removing[row.id] = true
  try {
    await deleteFile(row.id)
    toast.ok('文件已删除')
    selectedIds.value = selectedIds.value.filter((id) => id !== row.id)
    await load()
  } catch (e) {
    toast.err(e.message || '删除失败')
  } finally {
    removing[row.id] = false
  }
}

async function batchRemove() {
  if (!selectedIds.value.length || batchDeleting.value) return
  const ids = [...selectedIds.value]
  const yes = await confirm.ask({
    title: '批量删除文件',
    message: `确定删除选中的 ${ids.length} 个文件？\n将从磁盘永久删除这些文件，且不可恢复。`,
    confirmText: `确认删除（${ids.length}）`,
    danger: true,
  })
  if (!yes) return
  batchDeleting.value = true
  try {
    const d = await batchDeleteFiles(ids)
    const parts = [`已删除 ${d?.deleted ?? 0} 个`]
    if (d?.skipped) parts.push(`跳过 ${d.skipped} 个`)
    if (d?.failed) parts.push(`失败 ${d.failed} 个`)
    if (d?.deleted) toast.ok(parts.join('，'))
    else toast.warn('未删除任何文件：' + parts.join('，'))
    if (d?.failed_items?.length) toast.warn(`删除失败：${d.failed_items[0].name}：${d.failed_items[0].reason || '未知原因'}`)
    selectedIds.value = []
    await load()
  } catch (e) {
    toast.err(e.message || '批量删除失败')
  } finally {
    batchDeleting.value = false
  }
}

// ---- 预览 ----
const previewVisible = ref(false)
const preview = ref(null)
const previewUrl = ref('')
const previewLoading = ref(false)
const previewError = ref('')

function revokePreview() {
  if (previewUrl.value) {
    try {
      URL.revokeObjectURL(previewUrl.value)
    } catch {
      /* ignore */
    }
    previewUrl.value = ''
  }
}

async function openPreview(row) {
  revokePreview()
  preview.value = row
  previewError.value = ''
  previewVisible.value = true
  previewLoading.value = true
  previewing[row.id] = true
  try {
    const { blob } = await previewFileRequest(row.id)
    const k = row.kind || 'other'
    if (!['image', 'video', 'audio'].includes(k)) {
      previewError.value = '该文件类型不支持在线预览，请下载后查看。'
      return
    }
    previewUrl.value = URL.createObjectURL(blob)
  } catch (e) {
    previewError.value = e.message || '加载预览失败'
  } finally {
    previewLoading.value = false
    previewing[row.id] = false
  }
}

function closePreview() {
  revokePreview()
  preview.value = null
  previewError.value = ''
}

onMounted(load)
onUnmounted(revokePreview)
</script>

<style scoped>
.stats-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(280px, 1fr));
  gap: 16px;
}
.stats-block-title {
  font-size: 12.5px;
  font-weight: 600;
  color: var(--c-text-2);
  margin-bottom: 8px;
}
.stats-row {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 12.5px;
  padding: 3px 0;
}
.stats-name {
  width: 96px;
  flex-shrink: 0;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.stats-bar {
  flex: 1;
  height: 6px;
  border-radius: 3px;
  background: var(--c-bg-soft);
  overflow: hidden;
  min-width: 40px;
}
.stats-bar > span {
  display: block;
  height: 100%;
  border-radius: 3px;
  background: var(--c-primary);
}
.stats-val {
  width: 112px;
  text-align: right;
  flex-shrink: 0;
  white-space: nowrap;
}
</style>
