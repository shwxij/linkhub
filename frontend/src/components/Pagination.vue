<template>
  <div class="pager">
    <div>
      共 <b>{{ total }}</b> 条<span v-if="total > 0">，第 {{ page }} / {{ totalPages }} 页</span>
    </div>
    <div class="pager-btns">
      <button class="btn btn-sm" :disabled="page <= 1" @click="go(1)">首页</button>
      <button class="btn btn-sm" :disabled="page <= 1" @click="go(page - 1)">上一页</button>
      <button
        v-for="p in pages"
        :key="p"
        class="btn btn-sm"
        :class="{ active: p === page }"
        @click="go(p)"
      >
        {{ p }}
      </button>
      <button class="btn btn-sm" :disabled="page >= totalPages" @click="go(page + 1)">下一页</button>
      <button class="btn btn-sm" :disabled="page >= totalPages" @click="go(totalPages)">末页</button>
      <select class="select input-sm" style="width: auto" :value="pageSize" @change="onSize">
        <option v-for="s in sizes" :key="s" :value="s">{{ s }} 条/页</option>
      </select>
    </div>
  </div>
</template>

<script setup>
import { computed } from 'vue'

const props = defineProps({
  total: { type: Number, default: 0 },
  page: { type: Number, default: 1 },
  pageSize: { type: Number, default: 10 },
  sizes: { type: Array, default: () => [10, 20, 50] },
})
const emit = defineEmits(['update:page', 'update:pageSize', 'change'])

const totalPages = computed(() => Math.max(1, Math.ceil((props.total || 0) / (props.pageSize || 10))))
const pages = computed(() => {
  const tp = totalPages.value
  const cur = props.page
  let start = Math.max(1, cur - 2)
  let end = Math.min(tp, start + 4)
  start = Math.max(1, end - 4)
  const arr = []
  for (let i = start; i <= end; i += 1) arr.push(i)
  return arr
})
function go(p) {
  const v = Math.min(totalPages.value, Math.max(1, p))
  if (v === props.page) return
  emit('update:page', v)
  emit('change', { page: v, pageSize: props.pageSize })
}
function onSize(e) {
  const s = Number(e.target.value)
  emit('update:pageSize', s)
  emit('update:page', 1)
  emit('change', { page: 1, pageSize: s })
}
</script>
