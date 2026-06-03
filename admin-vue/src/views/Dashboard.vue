<script setup lang="ts">
/**
 * 仪表盘 (阶段 3)
 * 服务健康 + 多租户概览 (用户数 / 活跃槽位 / 启用调度)
 */
import { onMounted, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { Refresh } from '@element-plus/icons-vue'
import { fetchBackendJavaHealth, type ServiceHealth } from '@/api/health'
import { listUsers } from '@/api/users'
import { listSchedules } from '@/api/schedules'
import { getPoolStats, type PoolStats } from '@/api/pool'

defineOptions({ name: 'Dashboard' })

const loading = ref(false)
const javaHealth = ref<ServiceHealth | null>(null)
const userCount = ref<number | null>(null)
const activeSchedules = ref<number | null>(null)
const poolStats = ref<PoolStats | null>(null)

async function refresh() {
  loading.value = true
  try {
    javaHealth.value = await fetchBackendJavaHealth()
  } catch (err) {
    ElMessage.error(`Java 后端不通: ${(err as Error).message}`)
    javaHealth.value = null
  }

  // 各子系统健康 (失败不阻塞, 只 ElMessage)
  try {
    const users = await listUsers({ page: 0, size: 1 })
    userCount.value = users.totalElements
  } catch {
    userCount.value = null
  }

  try {
    const jobs = await listSchedules({ enabled: true })
    activeSchedules.value = jobs.length
  } catch {
    activeSchedules.value = null
  }

  try {
    poolStats.value = await getPoolStats()
  } catch {
    poolStats.value = null
  }

  loading.value = false
}

onMounted(refresh)
</script>

<template>
  <div>
    <el-row :gutter="12">
      <el-col :span="6">
        <el-card shadow="hover" class="metric-card">
          <div class="metric-label">Java 后端</div>
          <div class="metric-value" :class="javaHealth ? 'ok' : 'fail'">
            {{ javaHealth?.status ?? 'OFFLINE' }}
          </div>
          <div class="metric-sub">{{ javaHealth?.service ?? '-' }} v{{ javaHealth?.version ?? '-' }}</div>
        </el-card>
      </el-col>
      <el-col :span="6">
        <el-card shadow="hover" class="metric-card">
          <div class="metric-label">用户总数</div>
          <div class="metric-value">{{ userCount ?? '-' }}</div>
          <div class="metric-sub">多租户 (红线 3 隔离)</div>
        </el-card>
      </el-col>
      <el-col :span="6">
        <el-card shadow="hover" class="metric-card">
          <div class="metric-label">启用中的调度</div>
          <div class="metric-value">{{ activeSchedules ?? '-' }}</div>
          <div class="metric-sub">Quartz 集群 (ADR §3)</div>
        </el-card>
      </el-col>
      <el-col :span="6">
        <el-card shadow="hover" class="metric-card">
          <div class="metric-label">模拟器槽位</div>
          <div class="metric-value">{{ poolStats?.total ?? '-' }}</div>
          <div class="metric-sub">
            <span v-if="poolStats">
              <el-tag size="small" type="success">{{ poolStats.by_state.WARM ?? 0 }} WARM</el-tag>
              <el-tag size="small" type="warning" style="margin-left: 4px">
                {{ poolStats.by_state.BUSY ?? 0 }} BUSY
              </el-tag>
              <el-tag size="small" type="danger" style="margin-left: 4px">
                {{ poolStats.by_state.DEAD ?? 0 }} DEAD
              </el-tag>
            </span>
            <span v-else>离线</span>
          </div>
        </el-card>
      </el-col>
    </el-row>

    <el-card style="margin-top: 12px">
      <template #header>
        <div class="card-header">
          <span>系统健康</span>
          <el-button :icon="Refresh" :loading="loading" @click="refresh">刷新</el-button>
        </div>
      </template>

      <el-descriptions v-if="javaHealth" :column="2" border>
        <el-descriptions-item label="服务名">{{ javaHealth.service }}</el-descriptions-item>
        <el-descriptions-item label="版本">{{ javaHealth.version }}</el-descriptions-item>
        <el-descriptions-item label="状态">
          <el-tag type="success">{{ javaHealth.status }}</el-tag>
        </el-descriptions-item>
        <el-descriptions-item label="心跳时间">{{ javaHealth.timestamp }}</el-descriptions-item>
      </el-descriptions>
      <el-empty v-else description="Java 后端不可达" />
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
.metric-value.fail {
  color: #f56c6c;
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
</style>
