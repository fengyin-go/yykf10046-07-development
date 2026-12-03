<template>
  <section class="flow-panel" data-testid="prediction-flow-panel">
    <div class="flow-panel-head">
      <h3>预测申请流转 · 签收核对与值班补领</h3>
      <p>
        一笔预测申请在受理时冻结当时模型身份；执行器一次签收形成唯一有效执行。
        断线恢复时交回签收、从工作台重试都按原签收幂等核对；迟到回执只落回原申请。
        值班补领给出「可继续 / 等回执 / 恢复旧工件」。
      </p>
    </div>

    <div class="query-bar">
      <label class="query-field">
        <span>查单编号（申请编号 / 请求标识 / 签收号）</span>
        <input v-model="queryRef" data-testid="order-query-input" placeholder="例如 REQ-20261203-0001 或 REQ-OLD-001" @keyup.enter="queryOrder" />
      </label>
      <button class="btn primary" type="button" data-testid="order-query" :disabled="querying" @click="queryOrder">查单核对</button>
      <label class="actor-field duty">
        <span>值班人</span>
        <input v-model="dutyOperator" data-testid="duty-operator" />
      </label>
      <button class="btn" type="button" data-testid="flow-refresh-orders" @click="reload">刷新列表</button>
    </div>

    <p v-if="feedback" class="flow-feedback" :class="feedback.ok ? 'flow-ok' : 'flow-err'" role="alert" data-testid="order-feedback">
      {{ feedback.text }}
    </p>

    <div v-if="detail" class="order-detail" data-testid="order-detail">
      <header class="detail-head">
        <div>
          <h4>查单：<span class="mono">{{ detail.order.申请编号 }}</span></h4>
          <p class="muted-text">案例 {{ detail.order.案例编号 }}：{{ detail.order.案例正文 || '—' }}</p>
        </div>
        <span class="state-badge" :class="phaseClass(detail.order.阶段)" data-testid="detail-phase">{{ detail.order.流转状态 }}</span>
      </header>

      <div class="identity-grid">
        <div class="identity-card">
          <span class="id-label">受理时锁定模型</span>
          <strong>{{ detail.order.模型版本 }} · {{ detail.order.模型标识 }}</strong>
          <code>{{ detail.order.工件标识 }}</code>
        </div>
        <div class="identity-card" :class="{ mismatch: detail.reclaim_checks?.['签收与受理一致'] === false }">
          <span class="id-label">原签收身份</span>
          <strong>{{ detail.order.签收?.签收号 || '未签收' }}</strong>
          <code v-if="detail.order.签收">{{ detail.order.签收.模型版本 }} · {{ detail.order.签收.工件标识 }}</code>
          <code v-else>—</code>
        </div>
        <div class="identity-card" :class="{ mismatch: detail.reclaim_checks?.['回执与签收一致'] === false }">
          <span class="id-label">实际回执身份 / 类目</span>
          <strong v-if="detail.order.结果">{{ detail.order.结果.模型版本 }} · {{ detail.order.结果.预测类别 }}</strong>
          <strong v-else>尚无回执</strong>
          <code v-if="detail.order.结果">{{ detail.order.结果.工件标识 }} · 置信度 {{ detail.order.结果.置信度 || '—' }}</code>
          <code v-else>—</code>
        </div>
      </div>

      <div v-if="detail.reclaim_decision" class="reclaim-banner" :class="decisionClass(detail.reclaim_decision)" data-testid="reclaim-decision">
        值班补领结论：<strong>{{ detail.reclaim_decision }}</strong>
        <span class="muted-text">（有效执行 {{ detail.reclaim_checks?.['有效执行次数'] ?? 1 }} 次）</span>
      </div>

      <div v-if="detail.order.待处理原因" class="pending-reason" data-testid="pending-reason">
        <span>待处理原因：</span>{{ detail.order.待处理原因 }}
      </div>

      <div class="detail-actions">
        <button class="btn" type="button" data-testid="detail-claim" :disabled="busy" @click="act('claim')">执行器签收</button>
        <button class="btn" type="button" data-testid="detail-signoff" :disabled="busy" @click="act('signoff')">交回旧执行器签收</button>
        <button class="btn" type="button" data-testid="detail-receipt" :disabled="busy" @click="act('receipt')">收件确认</button>
        <button class="btn primary" type="button" data-testid="detail-retry" :disabled="busy" @click="act('retry')">从工作台重试原申请</button>
        <button class="btn" type="button" data-testid="detail-reclaim" :disabled="busy" @click="act('reclaim')">补领核对</button>
        <button class="btn warn" type="button" data-testid="detail-restore" :disabled="busy" @click="act('restore')">恢复旧工件</button>
      </div>

      <form class="result-form" @submit.prevent="submitResult">
        <h5>录入 / 交回结果回执（迟到回执按本单与签收号归因）</h5>
        <label><span>实际类目</span><input v-model="resultForm.category" data-testid="result-category" placeholder="例如 计费争议" required /></label>
        <label><span>置信度</span><input v-model="resultForm.confidence" data-testid="result-confidence" placeholder="例如 0.61" /></label>
        <label><span>签收号（核对用）</span><input v-model="resultForm.signoff" data-testid="result-signoff" :placeholder="detail.order.签收?.签收号 || '可选'" /></label>
        <button class="btn primary" type="submit" data-testid="submit-result" :disabled="busy">提交结果回执</button>
      </form>
    </div>

    <h4 class="flow-subtitle">全部预测申请（一次签收的模型身份可在查单时核对）</h4>
    <div class="table-scroll">
      <table class="data-table">
        <thead>
          <tr>
            <th>申请编号</th><th>案例编号</th><th>案例正文</th><th>实际模型</th><th>状态</th>
            <th>签收号</th><th>结果类目</th><th>待处理原因</th><th>操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="o in orders" :key="o.申请编号" :data-testid="`order-row-${o.申请编号}`">
            <td class="mono">{{ o.申请编号 }}</td>
            <td>{{ o.案例编号 }}</td>
            <td class="body-cell">{{ o.案例正文 || '—' }}</td>
            <td><span class="state-badge" :class="o.模型版本 === 'v2' ? 'badge-new' : 'badge-old'">{{ o.模型版本 }}</span></td>
            <td><span class="state-badge" :class="phaseClass(o.阶段)">{{ o.流转状态 }}</span></td>
            <td class="mono">{{ o.签收号 || '—' }}</td>
            <td>{{ o.预测类别 || '—' }}</td>
            <td class="reason-cell">{{ o.待处理原因 || '—' }}</td>
            <td class="row-actions">
              <button class="link" type="button" :data-testid="`query-${o.申请编号}`" @click="queryByRef(o.申请编号)">查单</button>
              <button class="link flow-action" type="button" :data-testid="`retry-${o.申请编号}`" @click="quickRetry(o.申请编号)">重试原申请</button>
              <button class="link flow-action" type="button" :data-testid="`reclaim-${o.申请编号}`" @click="quickReclaim(o.申请编号)">补领核对</button>
            </td>
          </tr>
          <tr v-if="!orders.length">
            <td colspan="9" class="empty-state">暂无预测申请；可由预测入口受理（POST /api/flow/orders）</td>
          </tr>
        </tbody>
      </table>
    </div>
  </section>
</template>

<script setup lang="ts">
import { onMounted, onUnmounted, reactive, ref } from 'vue'

import { flowApi, type FlowRecord } from '@/api/flow'

const orders = ref<FlowRecord[]>([])
const queryRef = ref('')
const dutyOperator = ref('值班员甲')
const querying = ref(false)
const busy = ref(false)
const feedback = ref<{ ok: boolean; text: string } | null>(null)
const detail = ref<{ order: FlowRecord; summary: FlowRecord; reclaim_decision: string; reclaim_checks: FlowRecord } | null>(null)
const resultForm = reactive({ category: '', confidence: '', signoff: '' })

function phaseClass(phase: string): string {
  if (phase === 'has_result' || phase === 'reviewed') return 'badge-effective'
  if (phase === 'reviewing') return 'badge-pending'
  if (phase === 'waiting' || phase === 'signed' || phase === 'dispatched') return 'badge-pending'
  if (phase === 'conflict') return 'badge-err'
  return 'badge-plain'
}

function decisionClass(decision: string): string {
  if (decision === '可继续') return 'decision-continue'
  if (decision === '等回执') return 'decision-wait'
  return 'decision-restore'
}

function showFeedback(ok: boolean, text: string) {
  feedback.value = { ok, text }
}

async function reload() {
  try {
    const res = await flowApi.listOrders()
    orders.value = res.items
    if (detail.value) await refreshDetail(detail.value.order.申请编号)
  } catch (error) {
    showFeedback(false, error instanceof Error ? error.message : '申请列表读取失败')
  }
}

async function refreshDetail(ref: string) {
  detail.value = await flowApi.getOrder(ref)
  queryRef.value = ref
}

async function queryOrder() {
  const ref = queryRef.value.trim()
  if (!ref) {
    showFeedback(false, '请输入申请编号或签收号')
    return
  }
  querying.value = true
  feedback.value = null
  try {
    // 签收号也要能查：先尝试直接查单，失败则从列表里按签收号匹配
    try {
      detail.value = await flowApi.getOrder(ref)
    } catch {
      const res = await flowApi.listOrders()
      const matched = res.items.find((o) => o.签收号 === ref || o.申请编号 === ref || o.请求标识 === ref)
      if (!matched) throw new Error(`查无此单：${ref}`)
      detail.value = await flowApi.getOrder(matched.申请编号)
      queryRef.value = matched.申请编号
    }
    resultForm.signoff = detail.value.order.签收?.签收号 || ''
    showFeedback(true, `已核对 ${detail.value.order.申请编号} 的模型身份与实际收件`)
  } catch (error) {
    detail.value = null
    showFeedback(false, error instanceof Error ? error.message : '查单失败')
  } finally {
    querying.value = false
  }
}

async function queryByRef(ref: string) {
  queryRef.value = ref
  await queryOrder()
}

async function runAction(name: string, task: () => Promise<FlowRecord>, success: string, refresh = true) {
  busy.value = true
  feedback.value = null
  try {
    const result = await task()
    if (result.ok === false) {
      showFeedback(false, result.message || `${name} 被拒绝`)
    } else {
      showFeedback(true, result.message || success)
      if (result.order) {
        detail.value = {
          order: result.order,
          summary: result.order,
          reclaim_decision: result.decision || detail.value?.reclaim_decision || '',
          reclaim_checks: result.checks || detail.value?.reclaim_checks || {},
        }
      }
      if (refresh) await reload()
      window.dispatchEvent(new CustomEvent('flow-changed'))
    }
  } catch (error) {
    showFeedback(false, error instanceof Error ? error.message : '操作失败')
  } finally {
    busy.value = false
  }
}

function currentRef(): string {
  return String(detail.value?.order.申请编号 || queryRef.value.trim())
}

function act(kind: string) {
  const ref = currentRef()
  if (!ref) {
    showFeedback(false, '请先查单选择一笔预测申请')
    return
  }
  const operator = { 操作人: dutyOperator.value, 值班人: dutyOperator.value }
  if (kind === 'claim') return runAction('签收', () => flowApi.claim(ref, operator), '签收完成')
  if (kind === 'signoff') return runAction('交回签收', () => flowApi.returnSignoff(ref, operator), '签收已交回核对')
  if (kind === 'receipt') return runAction('收件确认', () => flowApi.confirmReceipt(ref, operator), '收件已确认')
  if (kind === 'retry') return runAction('重试', () => flowApi.retryOrder(ref, operator), '重试已按原签收核对')
  if (kind === 'reclaim') return runAction('补领核对', () => flowApi.reclaim(ref, { 值班人: dutyOperator.value }), '补领核对完成')
  if (kind === 'restore') return runAction('恢复旧工件', () => flowApi.restoreArtifact(ref, operator), '旧工件已恢复')
}

async function submitResult() {
  const ref = currentRef()
  if (!ref) {
    showFeedback(false, '请先查单选择一笔预测申请')
    return
  }
  if (!resultForm.category.trim()) {
    showFeedback(false, '请填写实际类目')
    return
  }
  await runAction('结果回执', () => flowApi.submitResult(ref, {
    预测类别: resultForm.category.trim(),
    置信度: resultForm.confidence.trim(),
    签收号: resultForm.signoff.trim(),
    来源: '工作台回执录入',
  }), '结果回执已归因到原申请')
  resultForm.category = ''
  resultForm.confidence = ''
}

async function quickRetry(ref: string) {
  queryRef.value = ref
  await runAction('重试', () => flowApi.retryOrder(ref, { 操作人: dutyOperator.value }), '重试完成')
  await refreshDetail(ref).catch(() => undefined)
}

async function quickReclaim(ref: string) {
  queryRef.value = ref
  const res = await flowApi.reclaim(ref, { 值班人: dutyOperator.value })
  if (res.ok === false) {
    showFeedback(false, res.message || '补领核对失败')
    return
  }
  detail.value = { order: res.order, summary: res.order, reclaim_decision: res.decision, reclaim_checks: res.checks }
  showFeedback(true, res.message || '补领核对完成')
  await reload()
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
.query-bar { display: flex; flex-wrap: wrap; gap: 10px; align-items: flex-end; margin-bottom: 12px; }
.query-field, .actor-field { display: flex; flex-direction: column; gap: 4px; font-size: 12px; color: var(--muted); }
.query-field input { min-width: 280px; padding: 8px 10px; border: 1px solid #9eafa4; border-radius: 6px; font: inherit; }
.actor-field input { min-width: 140px; padding: 8px 10px; border: 1px solid #9eafa4; border-radius: 6px; font: inherit; }
.flow-feedback { padding: 9px 12px; border-radius: 8px; font-size: 13px; margin: 8px 0; }
.flow-ok { background: #e8f3ec; color: #1c5e3c; border: 1px solid #bfe0cc; }
.flow-err { background: #fdeceb; color: #b42318; border: 1px solid #f3c2bd; }
.flow-subtitle { margin: 18px 0 8px; font-size: 15px; color: #344e40; }
.mono { font-family: 'IBM Plex Mono', ui-monospace, monospace; font-size: 12px; white-space: nowrap; }
.muted-text { color: var(--muted); font-size: 12px; }
.state-badge { display: inline-block; padding: 2px 9px; border-radius: 999px; font-size: 12px; white-space: nowrap; border: 1px solid transparent; }
.badge-effective, .badge-new { background: #e6f4ec; color: #176b3f; border-color: #bfe0cc; }
.badge-pending { background: #fff4e5; color: #9a5b06; border-color: #f3d9b0; }
.badge-old { background: #f1f3f5; color: #52606d; border-color: #d8dee6; }
.badge-plain { background: #f6f8fb; color: #64748b; border-color: var(--border); }
.badge-err { background: #fdeceb; color: #b42318; border-color: #f3c2bd; }
.flow-action { margin-right: 8px; font-size: 13px; }
.body-cell { min-width: 200px; max-width: 320px; font-size: 12px; }
.reason-cell { min-width: 220px; max-width: 340px; font-size: 12px; color: #8a5a00; }
.order-detail { border: 1px solid var(--border); border-radius: 10px; padding: 14px 16px; margin: 12px 0; background: #fafdfb; }
.detail-head { display: flex; justify-content: space-between; gap: 12px; align-items: flex-start; }
.detail-head h4 { margin: 0 0 4px; font-size: 16px; }
.identity-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(230px, 1fr)); gap: 10px; margin: 12px 0; }
.identity-card { background: #fff; border: 1px solid var(--border); border-radius: 8px; padding: 10px 12px; display: flex; flex-direction: column; gap: 4px; }
.identity-card.mismatch { border-color: #e0a39c; background: #fdf3f2; }
.id-label { font-size: 12px; color: var(--muted); }
.identity-card code { font-size: 11px; color: #50665e; word-break: break-all; }
.reclaim-banner { padding: 10px 14px; border-radius: 8px; font-size: 14px; margin: 8px 0; }
.decision-continue { background: #e6f4ec; color: #176b3f; border: 1px solid #bfe0cc; }
.decision-wait { background: #fff4e5; color: #9a5b06; border: 1px solid #f3d9b0; }
.decision-restore { background: #f3efff; color: #5b3db3; border: 1px solid #d6ccf7; }
.pending-reason { background: #fff8ec; border: 1px solid #f0d9a8; color: #7c4a03; border-radius: 8px; padding: 9px 12px; font-size: 13px; line-height: 1.7; margin: 8px 0; }
.detail-actions { display: flex; flex-wrap: wrap; gap: 8px; margin: 12px 0; }
.btn.warn { border-color: #d6ccf7; color: #5b3db3; background: #f6f3ff; }
.result-form { display: flex; flex-wrap: wrap; gap: 10px; align-items: flex-end; border-top: 1px dashed var(--border); padding-top: 12px; }
.result-form h5 { width: 100%; margin: 0 0 2px; font-size: 13px; color: #344e40; }
.result-form label { display: flex; flex-direction: column; gap: 4px; font-size: 12px; color: var(--muted); }
.result-form input { padding: 8px 10px; border: 1px solid #9eafa4; border-radius: 6px; font: inherit; min-width: 160px; }
</style>
