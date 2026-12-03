<template>
  <section class="page handover-page" data-testid="handover-view">
    <header class="page-head">
      <div>
        <h2>转正交割工作台</h2>
        <p class="page-desc">
          模型版本试放转正 → 审批确认生效 → 推理生效交割单区分在途与新接预测；
          旧执行器签收、迟到回执、工作台重试与值班补领在此闭环，人工复核只按真正受理的结果继续。
        </p>
      </div>
    </header>

    <nav class="tab-bar" aria-label="转正交割流程页签">
      <button
        v-for="tab in tabs"
        :key="tab.key"
        class="tab-btn"
        :class="{ active: activeTab === tab.key }"
        type="button"
        :data-testid="`tab-${tab.key}`"
        @click="activeTab = tab.key"
      >{{ tab.label }}</button>
    </nav>

    <ModelPromotionPanel v-if="activeTab === 'promotion'" />
    <PredictionFlowPanel v-else-if="activeTab === 'orders'" />
    <ReviewFlowPanel v-else />
  </section>
</template>

<script setup lang="ts">
import { ref } from 'vue'

import ModelPromotionPanel from '@/components/ModelPromotionPanel.vue'
import PredictionFlowPanel from '@/components/PredictionFlowPanel.vue'
import ReviewFlowPanel from '@/components/ReviewFlowPanel.vue'

type TabKey = 'promotion' | 'orders' | 'review'
const tabs: { key: TabKey; label: string }[] = [
  { key: 'promotion', label: '版本转正与交割单' },
  { key: 'orders', label: '预测签收与查单' },
  { key: 'review', label: '人工复核' },
]
const activeTab = ref<TabKey>('promotion')
</script>

<style scoped>
.tab-bar { display: flex; flex-wrap: wrap; gap: 8px; margin: 8px 0 4px; }
.tab-btn { border: 1px solid var(--border); background: #fff; border-radius: 999px; padding: 8px 18px; font: inherit; font-size: 14px; cursor: pointer; color: #344e40; min-height: 40px; }
.tab-btn.active { background: #175849; border-color: #175849; color: #fff; font-weight: 700; }
.handover-page :deep(.flow-panel) { margin-top: 12px; }
</style>
