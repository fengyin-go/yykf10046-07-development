<template>
  <section class="flow-panel" data-testid="model-promotion-panel">
    <div class="flow-panel-head">
      <h3>试放转正 · 推理生效交割单</h3>
      <p>
        发布负责人选择试放版本发起「试放转正」后取得推理生效交割单；审批人在同一案例两次预测之间确认后，
        新接请求使用已生效版本，在途预测仍按签收时锁定的模型身份归因，旧版回收前可逐单核对待处理原因。
      </p>
    </div>

    <div class="actor-bar">
      <label class="actor-field">
        <span>发布负责人</span>
        <input v-model="actors.owner" data-testid="actor-owner" />
      </label>
      <label class="actor-field">
        <span>审批人</span>
        <input v-model="actors.approver" data-testid="actor-approver" />
      </label>
      <button class="btn" type="button" data-testid="flow-refresh" @click="reload">刷新流转状态</button>
    </div>

    <p v-if="feedback" class="flow-feedback" :class="feedback.ok ? 'flow-ok' : 'flow-err'" role="alert" data-testid="flow-feedback">
      {{ feedback.text }}
    </p>

    <form class="register-form" @submit.prevent="registerVersion">
      <span class="register-title">登记模型版本</span>
      <label class="actor-field">
        <span>版本号</span>
        <input v-model="registerForm.版本号" data-testid="register-version-no" placeholder="v1 / v2" required />
      </label>
      <label class="actor-field">
        <span>模型标识（可选）</span>
        <input v-model="registerForm.模型标识" data-testid="register-model-code" placeholder="MODEL-V2" />
      </label>
      <label class="actor-field grow">
        <span>工件标识（可选）</span>
        <input v-model="registerForm.工件标识" data-testid="register-artifact" placeholder="artifacts/models/v2/current" />
      </label>
      <label class="actor-field">
        <span>初始角色</span>
        <select v-model="registerForm.角色" data-testid="register-role">
          <option value="试放">试放</option>
          <option value="当前生效">当前生效（正式版）</option>
        </select>
      </label>
      <button class="btn primary" type="submit" data-testid="register-version-submit" :disabled="registering">
        {{ registering ? '登记中…' : '登记版本' }}
      </button>
    </form>

    <h4 class="flow-subtitle">模型版本流转（试放 → 转正 → 切换完成）</h4>
    <div class="table-scroll">
      <table class="data-table">
        <thead>
          <tr>
            <th>版本号</th><th>模型标识</th><th>工件标识</th><th>流转状态</th><th>版本角色</th>
            <th>默认执行器</th><th>负责人</th><th>流转操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="v in versions" :key="String(v.id)" :data-testid="`version-row-${v.id}`">
            <td><strong>{{ v.版本号 ?? '—' }}</strong></td>
            <td>{{ v.模型标识 ?? v.登记编号 ?? '—' }}</td>
            <td class="mono">{{ v.工件标识 ?? '—' }}</td>
            <td>
              <span class="state-badge" :class="lifecycleClass(v.流转状态)">{{ v.流转状态 ?? '通用记录' }}</span>
            </td>
            <td>{{ v.版本角色 ?? '—' }}</td>
            <td>{{ v.默认执行器 ?? '—' }}</td>
            <td>{{ v.负责人 ?? '—' }}</td>
            <td class="row-actions">
              <button
                v-if="lifecycle(v) === '试放'"
                class="link flow-action"
                type="button"
                :data-testid="`promote-${v.id}`"
                :disabled="busy === `promote-${v.id}`"
                @click="promote(v)"
              >试放转正</button>
              <button
                v-if="pendingNoteFor(v)"
                class="link flow-action"
                type="button"
                :data-testid="`approve-${v.id}`"
                :disabled="busy === `approve-${v.id}`"
                @click="approve(v, pendingNoteFor(v)!)"
              >审批确认转正</button>
              <button
                v-if="lifecycle(v) === '转正' && v.版本角色 !== '当前生效'"
                class="link flow-action"
                type="button"
                :data-testid="`recycle-${v.id}`"
                :disabled="busy === `recycle-${v.id}`"
                @click="recycle(v)"
              >请求回收</button>
              <button
                v-if="lifecycle(v) === '回收中'"
                class="link flow-action"
                type="button"
                :data-testid="`complete-recycle-${v.id}`"
                :disabled="busy === `complete-${v.id}`"
                @click="complete(v)"
              >完成回收/切换</button>
              <span v-if="!workflowVisible(v)" class="muted-text">走通用确认动作</span>
            </td>
          </tr>
          <tr v-if="!versions.length">
            <td colspan="8" class="empty-state">暂无模型版本，可在模型版本登记表登记 v1 / v2</td>
          </tr>
        </tbody>
      </table>
    </div>

    <h4 class="flow-subtitle">推理生效交割单（关联已受理预测，区分在途 / 新接）</h4>
    <div class="table-scroll">
      <table class="data-table">
        <thead>
          <tr>
            <th>交割单号</th><th>转正版本</th><th>原版本</th><th>状态</th><th>发布负责人</th>
            <th>审批人</th><th>在途</th><th>新接</th><th>单据</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="n in notes" :key="String(n.交割单号)" :data-testid="`note-row-${n.交割单号}`">
            <td class="mono">{{ n.交割单号 }}</td>
            <td><strong>{{ n.转正版本 }}</strong></td>
            <td>{{ n.原版本 || '—' }}</td>
            <td><span class="state-badge" :class="noteClass(n.状态)">{{ n.状态 }}</span></td>
            <td>{{ n.发布负责人 }}</td>
            <td>{{ n.审批人 || '待审批' }}</td>
            <td>{{ n.在途数量 ?? n.在途预测?.length ?? 0 }}</td>
            <td>{{ n.新接数量 ?? n.新接预测?.length ?? 0 }}</td>
            <td>
              <button class="link" type="button" :data-testid="`note-detail-${n.交割单号}`" @click="toggleNote(n.交割单号)">
                {{ expanded === n.交割单号 ? '收起交割单' : '查看交割单' }}
              </button>
            </td>
          </tr>
          <tr v-if="!notes.length">
            <td colspan="9" class="empty-state">尚未出具交割单：对试放版本执行「试放转正」后在此取得</td>
          </tr>
        </tbody>
      </table>
    </div>

    <article v-if="expanded" class="handover-doc" data-testid="handover-document">
      <template v-for="n in notes" :key="n.交割单号">
        <div v-if="n.交割单号 === expanded">
          <header class="doc-head">
            <div>
              <h4>推理生效交割单 <span class="mono">{{ n.交割单号 }}</span></h4>
              <p class="muted-text">
                {{ n.标题 }}；{{ n.原版本 }}（{{ n.原版本标识 || '—' }}） → {{ n.转正版本 }}（{{ n.转正版本标识 || '—' }}）
              </p>
            </div>
            <span class="state-badge" :class="noteClass(n.状态)" data-testid="doc-status">{{ n.状态 }}</span>
          </header>
          <dl class="doc-meta">
            <div><dt>发布负责人</dt><dd>{{ n.发布负责人 }} · {{ fmt(n.发起时间) }}</dd></div>
            <div><dt>审批人确认</dt><dd>{{ n.审批人 || '待确认' }}{{ n.审批时间 ? ` · ${fmt(n.审批时间)}` : '' }}</dd></div>
            <div><dt>生效时间</dt><dd>{{ n.生效时间 ? fmt(n.生效时间) : '—' }}</dd></div>
            <div><dt>切换完成时间</dt><dd>{{ n.切换完成时间 ? fmt(n.切换完成时间) : '—' }}</dd></div>
          </dl>

          <h5 class="bucket-title bucket-inflight">在途预测 · 实际使用旧版 {{ n.原版本 }}</h5>
          <div class="table-scroll">
            <table class="data-table compact">
              <thead><tr><th>申请编号</th><th>案例编号</th><th>案例正文</th><th>实际模型</th><th>签收号</th><th>状态</th><th>实际类目</th></tr></thead>
              <tbody>
                <tr v-for="o in n.在途预测" :key="`i-${o.申请编号}`" :data-testid="`inflight-${o.申请编号}`">
                  <td class="mono">{{ o.申请编号 }}</td><td>{{ o.案例编号 }}</td>
                  <td class="body-cell">{{ o.案例正文 || '—' }}</td>
                  <td><span class="state-badge badge-old">{{ o.模型版本 }}</span></td>
                  <td class="mono">{{ o.签收号 || '—' }}</td><td>{{ o.流转状态 }}</td>
                  <td>{{ o.预测类别 || '待回执' }}</td>
                </tr>
                <tr v-if="!n.在途预测?.length"><td colspan="7" class="empty-state">无在途预测</td></tr>
              </tbody>
            </table>
          </div>

          <h5 class="bucket-title bucket-new">新接预测 · 转正后使用 {{ n.转正版本 }}</h5>
          <div class="table-scroll">
            <table class="data-table compact">
              <thead><tr><th>申请编号</th><th>案例编号</th><th>案例正文</th><th>实际模型</th><th>签收号</th><th>状态</th><th>实际类目</th></tr></thead>
              <tbody>
                <tr v-for="o in n.新接预测" :key="`n-${o.申请编号}`" :data-testid="`newaccepted-${o.申请编号}`">
                  <td class="mono">{{ o.申请编号 }}</td><td>{{ o.案例编号 }}</td>
                  <td class="body-cell">{{ o.案例正文 || '—' }}</td>
                  <td><span class="state-badge badge-new">{{ o.模型版本 }}</span></td>
                  <td class="mono">{{ o.签收号 || '—' }}</td><td>{{ o.流转状态 }}</td>
                  <td>{{ o.预测类别 || '待回执' }}</td>
                </tr>
                <tr v-if="!n.新接预测?.length"><td colspan="7" class="empty-state">审批生效后暂无新接预测</td></tr>
              </tbody>
            </table>
          </div>
        </div>
      </template>
    </article>
  </section>
</template>

<script setup lang="ts">
import { onMounted, onUnmounted, reactive, ref } from 'vue'

import { flowApi, type FlowRecord } from '@/api/flow'

const versions = ref<FlowRecord[]>([])
const notes = ref<FlowRecord[]>([])
const expanded = ref<string | null>(null)
const busy = ref<string | null>(null)
const feedback = ref<{ ok: boolean; text: string } | null>(null)
const actors = reactive({ owner: '发布负责人-林岚', approver: '审批人-周衡' })
const registering = ref(false)
const registerForm = reactive({ 版本号: '', 模型标识: '', 工件标识: '', 角色: '试放' })

function lifecycle(v: FlowRecord): string {
  return String(v.流转状态 ?? '')
}

function lifecycleClass(lc: string): string {
  if (lc === '试放') return 'badge-trial'
  if (lc === '转正审批中') return 'badge-pending'
  if (lc === '转正') return 'badge-effective'
  if (lc === '切换完成') return 'badge-done'
  if (lc === '回收中') return 'badge-recycle'
  if (lc === '已回收') return 'badge-retired'
  return 'badge-plain'
}

function noteClass(status: string): string {
  if (status === '待审批') return 'badge-pending'
  if (status === '已生效') return 'badge-effective'
  if (status === '切换完成') return 'badge-done'
  return 'badge-plain'
}

function pendingNoteFor(v: FlowRecord): FlowRecord | null {
  return notes.value.find((n) => n.转正版本 === v.版本号 && n.状态 === '待审批') ?? null
}

function workflowVisible(v: FlowRecord): boolean {
  return lifecycle(v) === '试放' || lifecycle(v) === '转正审批中'
    || (lifecycle(v) === '转正' && v.版本角色 !== '当前生效')
    || lifecycle(v) === '回收中' || pendingNoteFor(v) !== null
}

function fmt(ts: string): string {
  return ts.replace('T', ' ').slice(0, 19)
}

function showFeedback(ok: boolean, text: string) {
  feedback.value = { ok, text }
}

async function reload() {
  try {
    const [vRes, nRes] = await Promise.all([flowApi.listVersions(), flowApi.listNotes()])
    versions.value = vRes.items
    notes.value = nRes.items
  } catch (error) {
    showFeedback(false, error instanceof Error ? error.message : '流转数据读取失败')
  }
}

function notifyChanged() {
  window.dispatchEvent(new CustomEvent('flow-changed'))
}

async function run(key: string, task: () => Promise<FlowRecord>, successPrefix: string) {
  busy.value = key
  feedback.value = null
  try {
    const result = await task()
    showFeedback(result.ok !== false, result.message || successPrefix)
    if (result.ok !== false) {
      if (result.交割单号) expanded.value = String(result.交割单号)
      await reload()
      notifyChanged()
    }
  } catch (error) {
    showFeedback(false, error instanceof Error ? error.message : '操作失败')
  } finally {
    busy.value = null
  }
}

function promote(v: FlowRecord) {
  return run(`promote-${v.id}`, () => flowApi.promote(String(v.版本号), { 发布负责人: actors.owner }), '试放转正已发起')
}

function approve(v: FlowRecord, note: FlowRecord) {
  return run(`approve-${v.id}`, () => flowApi.approveNote(String(note.交割单号), { 审批人: actors.approver }), '转正已审批确认')
}

function recycle(v: FlowRecord) {
  return run(`recycle-${v.id}`, () => flowApi.recycleVersion(String(v.版本号), {
    操作人: actors.owner, 回收原因: 'v2 已确认生效，发布端准备卸下旧版',
  }), '回收请求已登记')
}

function complete(v: FlowRecord) {
  const ref = v.回收单号 || v.版本号
  return run(`complete-${v.id}`, () => flowApi.completeRecycle(String(ref), { 操作人: actors.owner }), '回收完成与切换已登记')
}

function toggleNote(no: string) {
  expanded.value = expanded.value === no ? null : no
}

async function registerVersion() {
  if (!registerForm.版本号.trim()) {
    showFeedback(false, '请填写版本号')
    return
  }
  registering.value = true
  feedback.value = null
  try {
    const result = await flowApi.registerVersion({
      版本号: registerForm.版本号.trim(),
      模型标识: registerForm.模型标识.trim(),
      工件标识: registerForm.工件标识.trim(),
      版本角色: registerForm.角色,
      流转状态: registerForm.角色 === '当前生效' ? '转正' : '试放',
      负责人: actors.owner,
    })
    showFeedback(result.ok !== false, result.message || '版本已登记')
    if (result.ok !== false) {
      registerForm.版本号 = ''
      registerForm.模型标识 = ''
      registerForm.工件标识 = ''
      registerForm.角色 = '试放'
      await reload()
      notifyChanged()
    }
  } catch (error) {
    showFeedback(false, error instanceof Error ? error.message : '版本登记失败')
  } finally {
    registering.value = false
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
.actor-bar { display: flex; flex-wrap: wrap; gap: 12px; align-items: flex-end; margin-bottom: 12px; }
.actor-field { display: flex; flex-direction: column; gap: 4px; font-size: 12px; color: var(--muted); }
.actor-field input { min-width: 180px; padding: 7px 10px; border: 1px solid #9eafa4; border-radius: 6px; font: inherit; }
.actor-field select { min-width: 150px; padding: 7px 10px; border: 1px solid #9eafa4; border-radius: 6px; font: inherit; background: #fff; }
.register-form { display: flex; flex-wrap: wrap; gap: 10px; align-items: flex-end; background: #f6f9f7; border: 1px dashed #a9cfbd; border-radius: 10px; padding: 12px 14px; margin: 6px 0 4px; }
.register-title { font-size: 13px; font-weight: 700; color: #344e40; margin-right: 4px; align-self: center; }
.register-form .grow input { min-width: 240px; }
.flow-feedback { padding: 9px 12px; border-radius: 8px; font-size: 13px; margin: 8px 0; }
.flow-ok { background: #e8f3ec; color: #1c5e3c; border: 1px solid #bfe0cc; }
.flow-err { background: #fdeceb; color: #b42318; border: 1px solid #f3c2bd; }
.flow-subtitle { margin: 18px 0 8px; font-size: 15px; color: #344e40; }
.mono { font-family: 'IBM Plex Mono', ui-monospace, monospace; font-size: 12px; white-space: nowrap; }
.muted-text { color: var(--muted); font-size: 12px; }
.state-badge { display: inline-block; padding: 2px 9px; border-radius: 999px; font-size: 12px; white-space: nowrap; border: 1px solid transparent; }
.badge-trial { background: #eef4ff; color: #1f4fb8; border-color: #c7d8fb; }
.badge-pending { background: #fff4e5; color: #9a5b06; border-color: #f3d9b0; }
.badge-effective, .badge-new { background: #e6f4ec; color: #176b3f; border-color: #bfe0cc; }
.badge-done { background: #e3f0ea; color: #163e32; border-color: #a9cfbd; font-weight: 700; }
.badge-recycle { background: #f3efff; color: #5b3db3; border-color: #d6ccf7; }
.badge-retired, .badge-old { background: #f1f3f5; color: #52606d; border-color: #d8dee6; }
.badge-plain { background: #f6f8fb; color: #64748b; border-color: var(--border); }
.flow-action { margin-right: 10px; font-size: 13px; }
.handover-doc { margin-top: 14px; border: 1px solid #a9cfbd; border-radius: 12px; padding: 16px; background: #fafdfb; }
.doc-head { display: flex; justify-content: space-between; align-items: flex-start; gap: 12px; }
.doc-head h4 { margin: 0 0 4px; font-size: 17px; }
.doc-meta { display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 8px 18px; margin: 12px 0; }
.doc-meta dt { font-size: 12px; color: var(--muted); }
.doc-meta dd { margin: 2px 0 0; font-size: 13px; }
.bucket-title { margin: 14px 0 6px; font-size: 13px; padding-left: 8px; border-left: 4px solid #94a3b8; }
.bucket-inflight { border-color: #d97706; color: #9a5b06; }
.bucket-new { border-color: #176b3f; color: #176b3f; }
.data-table.compact th, .data-table.compact td { padding: 7px 9px; font-size: 12px; }
.body-cell { min-width: 220px; max-width: 360px; }
</style>
