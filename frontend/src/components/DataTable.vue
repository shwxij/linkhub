<template>
  <div>
    <div v-if="loading" class="loading-block"><span class="spinner"></span>加载中...</div>
    <div v-else-if="!items || items.length === 0" class="empty">
      <div class="empty-icon">{{ icon }}</div>
      <div>{{ emptyText }}</div>
      <div v-if="$slots.emptyAction" style="margin-top: 6px"><slot name="emptyAction" /></div>
    </div>
    <div v-else class="table-wrap">
      <table class="table">
        <thead>
          <tr>
            <th v-if="selectable" style="width: 36px; text-align: center">
              <input type="checkbox" :checked="allChecked" :indeterminate.prop="someChecked && !allChecked" title="全选当前页" @change="toggleAll($event.target.checked)" />
            </th>
            <th v-for="c in columns" :key="c.key" :style="c.width ? { width: c.width } : null">{{ c.label }}</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="(row, idx) in items" :key="row[rowKey] ?? idx" :class="{ 'row-selected': selectable && isSelected(row) }">
            <td v-if="selectable" style="text-align: center">
              <input type="checkbox" :checked="isSelected(row)" @change="toggleOne(row, $event.target.checked)" />
            </td>
            <td v-for="c in columns" :key="c.key" :class="c.cls">
              <slot :name="`cell-${c.key}`" :row="row" :value="row[c.key]" :index="idx">
                {{ c.format ? c.format(row[c.key], row) : row[c.key] }}
              </slot>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
  </div>
</template>

<script setup>
import { computed } from 'vue'

const props = defineProps({
  items: { type: Array, default: () => [] },
  columns: { type: Array, default: () => [] },
  loading: { type: Boolean, default: false },
  emptyText: { type: String, default: '暂无数据' },
  icon: { type: String, default: '📭' },
  rowKey: { type: String, default: 'id' },
  selectable: { type: Boolean, default: false },
  selected: { type: Array, default: () => [] },
})
const emit = defineEmits(['update:selected'])

const isSelected = (row) => props.selected.includes(row[props.rowKey])
const allChecked = computed(() => props.items.length > 0 && props.items.every((r) => props.selected.includes(r[props.rowKey])))
const someChecked = computed(() => props.items.some((r) => props.selected.includes(r[props.rowKey])))

function toggleAll(checked) {
  const pageKeys = props.items.map((r) => r[props.rowKey])
  if (checked) {
    const merged = new Set([...props.selected, ...pageKeys])
    emit('update:selected', [...merged])
  } else {
    emit('update:selected', props.selected.filter((id) => !pageKeys.includes(id)))
  }
}
function toggleOne(row, checked) {
  const k = row[props.rowKey]
  if (checked) {
    if (!props.selected.includes(k)) emit('update:selected', [...props.selected, k])
  } else {
    emit('update:selected', props.selected.filter((id) => id !== k))
  }
}

</script>

<style scoped>
.row-selected {
  background: var(--c-primary-soft);
}
</style>
