<script setup lang="ts">
/**
 * Prometheus 指标查看 + Grafana 仪表盘 (按 ADR 0006 §5)
 * - 摘要: 4 个核心指标卡 (订单成功率 / VLM 成本 / 活跃用户 / 套餐分布)
 * - 原始: Prometheus 文本 (供排查)
 * - 仪表盘: Grafana iframe 嵌入
 */
import { onMounted, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { Refresh, View } from '@element-plus/icons-vue'
import {
  fetchMetricsSummary,
  fetchPrometheusText,
  grafanaDashboardUrl,
  type MetricsSummary,
} from '@/api/metrics'

defineOptions({ name: 'Metrics' })

const loading = ref(false)
const summary = ref<MetricsSummary | null>(null)
const promText = ref<string>('')
const grafanaUrl = ref(grafanaDashboardUrl())

async function load() {
  loading.value = true
  try {
    summary.value = await fetchMetricsSummary()
  } catch (err) {
    ElMessage.error(`摘要加载失败: ${(err as Error).message}`)
    summary.value = null
  }

  try {
    promText.value = await fetchPrometheusText()
  } catch (err) {
    promText.value = `# 加载失败: ${(err as Error).message}`
  }

  loading.value = false
}

onMounted(load)
</script>

<template>
  <div>
    <!-- 关键指标卡 -->
    <el-row :gutter="12" v-if="summary">
      <el-col :span="6">
        <el-card shadow="hover" class="metric-card">
          <div class="metric-label">订单成功率 (今日)</div>
          <div
            class="metric-value"
            :class="summary.orderSuccessRate >= 0.8 ? 'ok' : 'warn'"
          >
            {{ (summary.orderSuccessRate * 100).toFixed(1) }}%
          </div>
          <div class="metric-sub">{{ summary.orderTotalToday }} 单</div>
        </el-card>
      </el-col>
      <el-col :span="6">
        <el-card shadow="hover" class="metric-card">
          <div class="metric-label">VLM 成本 (今日)</div>
          <div
            class="metric-value"
            :class="summary.vlmCostTodayYuan > 5 ? 'warn' : 'ok'"
          >
            ¥{{ summary.vlmCostTodayYuan.toFixed(2) }}
          </div>
          <div class="metric-sub">红线 2: 单订单 ≤ ¥0.1</div>
        </el-card>
      </el-col>
      <el-col :span="6">
        <el-card shadow="hover" class="metric-card">
          <div class="metric-label">VLM 调用/订单</div>
          <div class="metric-value">{{ summary.vlmCallsPerOrder.toFixed(1) }}</div>
          <div class="metric-sub">平均值</div>
        </el-card>
      </el-col>
      <el-col :span="6">
        <el-card shadow="hover" class="metric-card">
          <div class="metric-label">活跃用户</div>
          <div class="metric-value">{{ summary.activeUsers }}</div>
          <div class="metric-sub">DAU</div>
        </el-card>
      </el-col>
    </el-row>

    <el-row :gutter="12" style="margin-top: 12px" v-if="summary">
      <el-col :span="12">
        <el-card shadow="hover">
          <template #header>模拟器槽位分布</template>
          <div v-if="summary.emulatorSlots" class="slot-dist">
            <div
              v-for="(count, state) in summary.emulatorSlots.byState"
              :key="state"
              class="slot-chip"
            >
              <el-tag
                :type="
                  state === 'WARM' ? 'success' :
                  state === 'DEAD' ? 'danger' :
                  state === 'BUSY' ? 'warning' : 'info'
                "
                effect="dark"
              >
                {{ state }}: {{ count }}
              </el-tag>
            </div>
            <div class="slot-total">总计: {{ summary.emulatorSlots.total }}</div>
          </div>
          <el-empty v-else description="无数据" :image-size="60" />
        </el-card>
      </el-col>
      <el-col :span="12">
        <el-card shadow="hover">
          <template #header>套餐分布</template>
          <div v-if="summary.planDistribution" class="plan-dist">
            <div
              v-for="(count, plan) in summary.planDistribution"
              :key="plan"
              class="plan-chip"
            >
              <el-tag
                :type="plan === 'TEAM' ? 'danger' : plan === 'PRO' ? 'warning' : 'info'"
                effect="dark"
              >
                {{ plan }}: {{ count }}
              </el-tag>
            </div>
          </div>
          <el-empty v-else description="无数据" :image-size="60" />
        </el-card>
      </el-col>
    </el-row>

    <!-- Grafana 嵌入 -->
    <el-card style="margin-top: 12px">
      <template #header>
        <div class="card-header">
          <span>
            <el-icon><View /></el-icon>
            Grafana 仪表盘
          </span>
          <a v-if="grafanaUrl" :href="grafanaUrl" target="_blank">
            <el-button text type="primary">新窗口打开 →</el-button>
          </a>
        </div>
      </template>
      <div v-if="grafanaUrl" class="grafana-frame">
        <iframe
          :src="grafanaUrl"
          width="100%"
          height="500"
          frameborder="0"
        />
      </div>
      <el-empty v-else description="未配置 VITE_GRAFANA_DASHBOARD_URL" :image-size="80" />
    </el-card>

    <!-- Prometheus 原始文本 -->
    <el-card style="margin-top: 12px">
      <template #header>
        <div class="card-header">
          <span>Prometheus 原始指标</span>
          <el-button :icon="Refresh" :loading="loading" @click="load">刷新</el-button>
        </div>
      </template>
      <pre class="prom-text">{{ promText || '加载中...' }}</pre>
    </el-card>
  </div>
</template>

<style scoped>
.metric-card {
  text-align: center;
}
.metric-label {
  font-size: 12px;
  color: #909399;
}
.metric-value {
  font-size: 28px;
  font-weight: 600;
  margin-top: 4px;
}
.metric-value.ok {
  color: #67c23a;
}
.metric-value.warn {
  color: #e6a23c;
}
.metric-sub {
  font-size: 12px;
  color: #909399;
  margin-top: 4px;
}
.card-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
}
.card-header > span {
  display: flex;
  align-items: center;
  gap: 6px;
  font-weight: 600;
}
.slot-dist,
.plan-dist {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
}
.slot-total {
  margin-left: auto;
  font-size: 13px;
  color: #909399;
}
.grafana-frame {
  background: #f0f2f5;
  border-radius: 8px;
  overflow: hidden;
}
.prom-text {
  font-size: 12px;
  background: #1e1e1e;
  color: #d4d4d4;
  padding: 12px;
  border-radius: 6px;
  max-height: 400px;
  overflow: auto;
  margin: 0;
  white-space: pre;
  font-family: monospace;
}
</style>
