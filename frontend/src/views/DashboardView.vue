<template>
  <div class="page">
    <div class="page-head">
      <div>
        <div class="page-title">仪表盘</div>
        <div class="page-sub">任务与存储概览 · 数据{{ isAdmin ? '全局' : '仅本人' }}范围</div>
      </div>
      <div class="row">
        <span class="dim">{{ refreshedAt ? `更新于 ${refreshedAt}` : '' }}</span>
        <button class="btn btn-sm" :disabled="loading" @click="load">
          <span v-if="loading" class="spinner"></span>刷新
        </button>
      </div>
    </div>

    <div v-if="errorMsg" class="alert alert-danger">{{ errorMsg }}</div>

    <!-- 统计卡片 -->
    <div class="stat-grid">
      <div class="stat-card accent-primary">
        <span class="stat-ico">📦</span>
        <span class="stat-label">任务总数</span>
        <span class="stat-num">{{ loading && !data ? '—' : data?.cards?.total ?? 0 }}</span>
        <span class="stat-foot">进行中 {{ data?.cards?.active ?? 0 }} 个</span>
      </div>
      <div class="stat-card accent-warning">
        <span class="stat-ico">⬇️</span>
        <span class="stat-label">下载中</span>
        <span class="stat-num">{{ loading && !data ? '—' : data?.cards?.downloading ?? 0 }}</span>
        <span class="stat-foot">排队/暂停 {{ Math.max(0, (data?.cards?.active ?? 0) - (data?.cards?.downloading ?? 0)) }} 个</span>
      </div>
      <div class="stat-card accent-success">
        <span class="stat-ico">✅</span>
        <span class="stat-label">已完成</span>
        <span class="stat-num">{{ loading && !data ? '—' : data?.cards?.completed ?? 0 }}</span>
        <span class="stat-foot">成功率 {{ data?.success_rate == null ? '暂无数据' : data.success_rate + '%' }}</span>
      </div>
      <div class="stat-card accent-danger">
        <span class="stat-ico">⚠️</span>
        <span class="stat-label">失败</span>
        <span class="stat-num">{{ loading && !data ? '—' : data?.cards?.failed ?? 0 }}</span>
        <span class="stat-foot">可在任务中心重试</span>
      </div>
      <div class="stat-card">
        <span class="stat-ico">💾</span>
        <span class="stat-label">存储占用</span>
        <span class="stat-num" style="font-size: 21px">{{ loading && !data ? '—' : fmtBytes(data?.cards?.usage ?? 0) }}</span>
        <span class="stat-foot">磁盘剩余 {{ fmtBytes(data?.cards?.disk_free ?? 0) }}</span>
      </div>
    </div>

    <!-- 图表 -->
    <div class="chart-grid">
      <div class="card">
        <div class="card-title">近 7 天任务趋势 <span class="card-sub">创建数 / 完成数</span></div>
        <div v-if="!hasTrend" class="chart-empty"><span style="font-size: 26px">📈</span>暂无数据</div>
        <div v-show="hasTrend" ref="trendRef" class="chart-box"></div>
      </div>
      <div class="card">
        <div class="card-title">来源占比</div>
        <div v-if="!hasDist" class="chart-empty"><span style="font-size: 26px">🧩</span>暂无数据</div>
        <div v-show="hasDist" ref="distRef" class="chart-box"></div>
      </div>
      <div class="card">
        <div class="card-title">任务成功率</div>
        <div v-if="data && data.success_rate == null" class="chart-empty"><span style="font-size: 26px">🎯</span>暂无数据</div>
        <div v-else v-show="data && data.success_rate != null" ref="rateRef" class="chart-box"></div>
      </div>
    </div>

    <!-- 最近列表 -->
    <div class="chart-grid chart-grid-bottom">
      <div class="card">
        <div class="card-title">
          最近任务
          <router-link to="/tasks" class="card-sub" style="color: var(--c-primary)">查看全部 →</router-link>
        </div>
        <div v-if="!data?.recent_tasks?.length" class="empty" style="padding: 22px">暂无数据</div>
        <div v-else class="mini-list">
          <div v-for="t in data.recent_tasks" :key="t.task_no" class="mini-row">
            <span>{{ SOURCE_ICON[t.source_type] || '🔗' }}</span>
            <span class="ellipsis grow" :title="t.title">{{ t.title }}</span>
            <span class="badge" :class="statusClass(t.status)">{{ statusLabel(t.status) }}</span>
            <span class="mini-time">{{ fmtTime(t.created_at, false) }}</span>
          </div>
        </div>
      </div>
      <div class="card">
        <div class="card-title">最近解析</div>
        <div v-if="!data?.recent_parses?.length" class="empty" style="padding: 22px">暂无数据</div>
        <div v-else class="mini-list">
          <div v-for="(p, i) in data.recent_parses" :key="i" class="mini-row">
            <span class="badge badge-muted">{{ SOURCE_LABEL[p.source_type] || p.source_type }}</span>
            <span class="ellipsis grow" :title="p.raw">{{ p.raw }}</span>
            <span class="mini-time">{{ fmtTime(p.created_at, false) }}</span>
          </div>
        </div>
      </div>
      <div class="card">
        <div class="card-title">最近操作</div>
        <div v-if="!data?.recent_ops?.length" class="empty" style="padding: 22px">暂无数据</div>
        <div v-else class="mini-list">
          <div v-for="(o, i) in data.recent_ops" :key="i" class="mini-row">
            <span class="badge" :class="o.result === 'success' ? 'badge-success' : 'badge-danger'">{{ o.result === 'success' ? '成功' : '失败' }}</span>
            <span class="ellipsis grow" :title="`${o.module} / ${o.action}`">{{ o.username }} · {{ o.module }}/{{ o.action }}</span>
            <span class="mini-time">{{ fmtTime(o.time, false) }}</span>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { ref, computed, onMounted, onUnmounted, nextTick, watch } from 'vue'
import * as echarts from 'echarts'
import { getDashboard } from '../api'
import { useAuthStore } from '../stores/auth'
import { useThemeStore } from '../stores/theme'
import { fmtBytes, fmtTime, SOURCE_LABEL, SOURCE_ICON, STATUS_META, statusLabel, statusClass, chartPalette } from '../utils/format'

const auth = useAuthStore()
const theme = useThemeStore()
const isAdmin = computed(() => auth.isAdmin)

const data = ref(null)
const loading = ref(false)
const errorMsg = ref('')
const refreshedAt = ref('')

const trendRef = ref(null)
const distRef = ref(null)
const rateRef = ref(null)
let trendChart = null
let distChart = null
let rateChart = null

const hasTrend = computed(() => {
  const d = data.value?.trend_7d || []
  return d.some((x) => (x.total || 0) > 0 || (x.completed || 0) > 0)
})
const hasDist = computed(() => (data.value?.source_dist || []).some((x) => (x.source === 'other' ? false : (x.count || 0) > 0)))

function disposeCharts() {
  ;[trendChart, distChart, rateChart].forEach((c) => {
    if (c) c.dispose()
  })
  trendChart = distChart = rateChart = null
}

function tooltipStyle(p) {
  return {
    backgroundColor: p.tooltipBg,
    borderColor: p.split,
    textStyle: { color: p.tooltipText, fontSize: 12 },
  }
}

function renderTrend() {
  if (!trendRef.value || !hasTrend.value) return
  if (!trendChart) trendChart = echarts.init(trendRef.value)
  const p = chartPalette()
  const d = data.value?.trend_7d || []
  trendChart.setOption(
    {
      color: [p.series[0], p.series[1]],
      tooltip: { trigger: 'axis', ...tooltipStyle(p) },
      legend: { data: ['创建任务', '完成任务'], textStyle: { color: p.text2, fontSize: 12 }, top: 0, right: 0 },
      grid: { left: 34, right: 12, top: 34, bottom: 24 },
      xAxis: {
        type: 'category',
        data: d.map((x) => x.date),
        axisLine: { lineStyle: { color: p.split } },
        axisLabel: { color: p.axis, fontSize: 11 },
        axisTick: { show: false },
      },
      yAxis: {
        type: 'value',
        minInterval: 1,
        splitLine: { lineStyle: { color: p.split } },
        axisLabel: { color: p.axis, fontSize: 11 },
      },
      series: [
        {
          name: '创建任务',
          type: 'bar',
          barMaxWidth: 22,
          itemStyle: { borderRadius: [5, 5, 0, 0] },
          data: d.map((x) => x.total || 0),
        },
        {
          name: '完成任务',
          type: 'bar',
          barMaxWidth: 22,
          itemStyle: { borderRadius: [5, 5, 0, 0] },
          data: d.map((x) => x.completed || 0),
        },
      ],
    },
    true
  )
  trendChart.resize()
}

function renderDist() {
  if (!distRef.value || !hasDist.value) return
  if (!distChart) distChart = echarts.init(distRef.value)
  const p = chartPalette()
  const dist = (data.value?.source_dist || []).filter((x) => x.source !== 'other' && (x.count || 0) > 0)
  distChart.setOption(
    {
      color: p.series,
      tooltip: { trigger: 'item', ...tooltipStyle(p), formatter: '{b}: {c} 个 ({d}%)' },
      legend: { bottom: 0, textStyle: { color: p.text2, fontSize: 12 }, icon: 'circle' },
      series: [
        {
          type: 'pie',
          radius: ['42%', '66%'],
          center: ['50%', '44%'],
          avoidLabelOverlap: true,
          itemStyle: { borderColor: p.tooltipBg, borderWidth: 2, borderRadius: 4 },
          label: { show: false },
          data: dist.map((x) => ({ name: SOURCE_LABEL[x.source] || x.source, value: x.count || 0 })),
        },
      ],
    },
    true
  )
  distChart.resize()
}

function renderRate() {
  if (!rateRef.value || data.value?.success_rate == null) return
  if (!rateChart) rateChart = echarts.init(rateRef.value)
  const p = chartPalette()
  const rate = Number(data.value.success_rate || 0)
  rateChart.setOption(
    {
      tooltip: { trigger: 'item', ...tooltipStyle(p) },
      series: [
        {
          type: 'gauge',
          startAngle: 210,
          endAngle: -30,
          min: 0,
          max: 100,
          radius: '92%',
          center: ['50%', '56%'],
          progress: { show: true, width: 14, roundCap: true, itemStyle: { color: rate >= 80 ? p.series[1] : rate >= 50 ? p.series[2] : p.series[3] } },
          axisLine: { lineStyle: { width: 14, color: [[1, p.split]] } },
          pointer: { show: false },
          axisTick: { show: false },
          splitLine: { show: false },
          axisLabel: { show: false },
          title: { offsetCenter: [0, '30%'], fontSize: 12, color: p.text2 },
          detail: {
            fontSize: 24,
            fontWeight: 700,
            offsetCenter: [0, '-4%'],
            color: p.text,
            formatter: '{value}%',
          },
          data: [{ value: rate, name: '成功 / (成功+失败)' }],
        },
      ],
    },
    true
  )
  rateChart.resize()
}

function renderAll() {
  nextTick(() => {
    renderTrend()
    renderDist()
    renderRate()
  })
}

async function load() {
  loading.value = true
  errorMsg.value = ''
  try {
    const d = await getDashboard()
    data.value = d
    refreshedAt.value = fmtTime(new Date().toISOString()).slice(11)
    renderAll()
  } catch (e) {
    errorMsg.value = e.message || '加载仪表盘失败'
  } finally {
    loading.value = false
  }
}

function onResize() {
  ;[trendChart, distChart, rateChart].forEach((c) => c && c.resize())
}

watch(
  () => theme.theme,
  () => {
    renderAll()
  }
)

onMounted(() => {
  load()
  window.addEventListener('resize', onResize)
})
onUnmounted(() => {
  window.removeEventListener('resize', onResize)
  disposeCharts()
})
</script>
