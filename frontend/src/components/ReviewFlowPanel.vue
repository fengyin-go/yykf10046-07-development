<template>
  <section class="flow-panel" data-testid="review-flow-panel">
    <div class="flow-panel-head">
      <h3>人工复核 · 按真正受理的结果继续</h3>
      <p>
        分别为 v1 原结果与 v2 新结果发起复核，发起时快照模型版本与实际类目；
        没有真正受理结果的申请不能发起复核。复核确认后版本身份与最终类目回写原申请与预测投影。
      </p>
    </div>

    <form class="review-form" @submit.prevent="submitReview">
      <label class="review-field">
        <span>预测申请编号（两份原结果分别选择）</span>
        <input v-model="form.orderRef" list="order-options" data-testid="review-order-ref" placeholder="选择或输入 REQ 申请编号" required />
        <datalist id="order-options">
          <option v-for="o in orderOptions" :key="o.申请编号" :value="o.申请编号">
            {{ o.模型版本 }} / {{ o.预测类别 || '无结果' }} / {{ o.案例编号 }}
          </option>
        </datalist>
      </label>
      <label class="review-field narrow">
        <span>复核人员</span>
        <input v-model="form.reviewer" data-testid="reviewer-name" />
      </label>
      <label class="review-field wide">
        <span>复核意见</span>
        <input v-model="form.opinion" data-testid="review-opinion" placeholder="核对版本身份、签收与实际类目" />
      </label>
      <label class="review-field narrow">
        <span>最终类别（留空取实际类目）</span>
        <input v-model="form.finalCategory" data-testid="review-final-category" />
      </label>
      <button class="btn primary" type="submit" data-testid="create-flow-review" :disabled="submitting">
        {{ submitting ? '提交中…' : '发起复核' }}
      </button>
    </form>

    <p v-if="feedback" class="flow-feedback" :class="feedback.ok ? 'flow-ok' : 'flow-err'" role="alert" data-testid="review-feedback">
      {{ feedback.text }}
    </p>

    <div class="table-scroll">
      <table class="data-table">
        <thead>
          <tr>
            <th>复核编号</th><th>关联预测申请</th><th>版本快照</th><th>实际类目</th>
            <th>最终类别</th><th>复核人员</th><th>状态</th><th>操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="r in reviews" :key="String(r.id)" :data-testid="`flow-review-row-${r.id}`">
            <td class="mono">{{ r.登记编号 || r.复核编号 }}</td>
            <td class="mono">{{ r.申请编号 || r.预测编号 }}</td>
            <td><span class="state-badge" :class="r.模型版本快照 === 'v2' ? 'badge-new' : 'badge-old'" data-testid="review-version">{{ r.模型版本快照 ?? '—' }}</span></td>
            <td>{{ r.实际类目 ?? '—' }}</td>
            <td>{{ r.最终类别 ?? '—' }}</td>
            <td>{{ r.复核人员 }}</td>
            <td><span class="state-badge" :class="r.status === '已确认' ? 'badge-effective' : 'badge-pending'">{{ r.status }}</span></td>
            <td class="row-actions">
              <button
                v-if="r.status !== '已确认'"
                class="link flow-action"
                type="button"
                :data-testid="`confirm-flow-review-${r.id}`"
                :disabled="busyId === r.id"
                @click="confirm(r)"
              >确认复核</button>
              <span v-else class="muted-text">已确认</span>
            </td>
          </tr>
          <tr v-if="!reviews.length">
            <td colspan="8" class="empty-state">暂无流程复核单：为两份已受理结果分别发起复核</td>
          </tr>
        </tbody>
      </table>
    </div>
  </section>
</template>

<script setup lang="ts">
import { onMounted, onUnmounted, reactive, ref } from 'vue'

import { flowApi, type FlowRecord } from '@/api/flow'

const reviews = ref<FlowRecord[]>([])
const orderOptions = ref<FlowRecord[]>([])
const submitting = ref(false)
const busyId = ref<string | number | null>(null)
const feedback = ref<{ ok: boolean; text: string } | null>(null)
const form = reactive({ orderRef: '', reviewer: '复核员-沈砚', opinion: '', finalCategory: '' })

function showFeedback(ok: boolean, text: string) {
  feedback.value = { ok, text }
}

async function reload() {
  try {
    const [rRes, oRes] = await Promise.all([flowApi.listReviews(), flowApi.listOrders()])
    reviews.value = rRes.items
    orderOptions.value = oRes.items
  } catch (error) {
    showFeedback(false, error instanceof Error ? error.message : '复核数据读取失败')
  }
}

async function submitReview() {
  if (!form.orderRef.trim()) {
    showFeedback(false, '请填写或选择预测申请编号')
    return
  }
  submitting.value = true
  feedback.value = null
  try {
    const result = await flowApi.createReview({
      申请编号: form.orderRef.trim(),
      复核人员: form.reviewer.trim() || '复核员',
      复核意见: form.opinion.trim(),
      最终类别: form.finalCategory.trim(),
    })
    if (result.ok === false) {
      showFeedback(false, result.message || '复核发起失败')
    } else {
      showFeedback(true, result.message || '复核已发起')
      form.opinion = ''
      form.finalCategory = ''
      await reload()
      window.dispatchEvent(new CustomEvent('flow-changed'))
    }
  } catch (error) {
    showFeedback(false, error instanceof Error ? error.message : '复核发起失败')
  } finally {
    submitting.value = false
  }
}

async function confirm(r: FlowRecord) {
  busyId.value = r.id
  feedback.value = null
  try {
    const result = await flowApi.confirmReview(r.id, { 复核人员: r.复核人员 || form.reviewer })
    if (result.ok === false) {
      showFeedback(false, result.message || '复核确认失败')
    } else {
      showFeedback(true, result.message || '复核已确认')
      await reload()
      window.dispatchEvent(new CustomEvent('flow-changed'))
    }
  } catch (error) {
    showFeedback(false, error instanceof Error ? error.message : '复核确认失败')
  } finally {
    busyId.value = null
  }
}

function onFlowChanged() {
  void reload()
}

onMounted(() => {
  void reload()
  window.addEventListener('flow-changed', onFlowChanged)
})
onUnmounted(() => window.removeEventListener('flow-changed', onFlowChanged))
</script>

<style scoped>
.flow-panel { background: #fff; border: 1px solid var(--border); border-radius: 12px; padding: 16px 18px; margin: 16px 0; }
.flow-panel-head h3 { margin: 0 0 6px; font-size: 18px; }
.flow-panel-head p { margin: 0 0 12px; color: var(--muted); font-size: 13px; line-height: 1.7; }
.review-form { display: flex; flex-wrap: wrap; gap: 12px; align-items: flex-end; background: #f6f9f7; border: 1px solid var(--border); border-radius: 10px; padding: 14px; margin-bottom: 12px; }
.review-field { display: flex; flex-direction: column; gap: 4px; font-size: 12px; color: var(--muted); }
.review-field input { padding: 8px 10px; border: 1px solid #9eafa4; border-radius: 6px; font: inherit; min-width: 180px; }
.review-field.wide { flex: 1; min-width: 240px; }
.review-field.narrow { min-width: 150px; }
.flow-feedback { padding: 9px 12px; border-radius: 8px; font-size: 13px; margin: 8px 0; }
.flow-ok { background: #e8f3ec; color: #1c5e3c; border: 1px solid #bfe0cc; }
.flow-err { background: #fdeceb; color: #b42318; border: 1px solid #f3c2bd; }
.mono { font-family: 'IBM Plex Mono', ui-monospace, monospace; font-size: 12px; white-space: nowrap; }
.muted-text { color: var(--muted); font-size: 12px; }
.state-badge { display: inline-block; padding: 2px 9px; border-radius: 999px; font-size: 12px; white-space: nowrap; border: 1px solid transparent; }
.badge-effective, .badge-new { background: #e6f4ec; color: #176b3f; border-color: #bfe0cc; }
.badge-pending { background: #fff4e5; color: #9a5b06; border-color: #f3d9b0; }
.badge-old { background: #f1f3f5; color: #52606d; border-color: #d8dee6; }
.flow-action { margin-right: 8px; font-size: 13px; }
</style>
