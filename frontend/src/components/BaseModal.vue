<template>
  <div v-if="modelValue" class="modal-mask" @click.self="onMask">
    <div class="modal" :class="sizeClass" role="dialog" aria-modal="true">
      <div class="modal-head">
        <h3>{{ title }}</h3>
        <button class="icon-btn" @click="close" aria-label="关闭">✕</button>
      </div>
      <div class="modal-body">
        <slot />
      </div>
      <div v-if="$slots.footer" class="modal-foot">
        <slot name="footer" />
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed } from 'vue'

const props = defineProps({
  modelValue: Boolean,
  title: { type: String, default: '' },
  size: { type: String, default: '' }, // '', 'lg', 'sm'
  closeOnMask: { type: Boolean, default: true },
})
const emit = defineEmits(['update:modelValue', 'close'])
const sizeClass = computed(() => (props.size === 'lg' ? 'modal-lg' : props.size === 'sm' ? 'modal-sm' : ''))
function close() {
  emit('update:modelValue', false)
  emit('close')
}
function onMask() {
  if (props.closeOnMask) close()
}
</script>
