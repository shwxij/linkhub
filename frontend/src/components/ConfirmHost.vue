<template>
  <div v-if="store.item" class="modal-mask" @click.self="cancel">
    <div class="modal modal-sm" role="dialog" aria-modal="true">
      <div class="modal-head">
        <h3>{{ store.item.title }}</h3>
        <button class="icon-btn" @click="cancel" aria-label="关闭">✕</button>
      </div>
      <div class="modal-body" style="white-space: pre-wrap">{{ store.item.message }}</div>
      <div class="modal-foot">
        <button class="btn" @click="cancel">{{ store.item.cancelText }}</button>
        <button class="btn" :class="store.item.danger ? 'btn-danger' : 'btn-primary'" @click="ok">
          {{ store.item.confirmText }}
        </button>
      </div>
    </div>
  </div>
</template>

<script setup>
import { useConfirmStore } from '../stores/confirm'
const store = useConfirmStore()
function cancel() {
  store.close(false)
}
function ok() {
  store.close(true)
}
</script>
