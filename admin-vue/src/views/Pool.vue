<script setup lang="ts">
/**
 * 模拟器池状态 (按 ADR 0005 §2)
 * 5s 轮询; 槽位列表 + 心跳; 异常标红 (DEAD)
 * 数据源: Python FastAPI /api/v1/pool/slots (经 admin-vue 直连或经 Java 转发)
 */
import { computed, onMounted, onUnmounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { Refresh, Cellphone } from '@element-plus/icons-vue'
import { listPoolSlots, getPoolStats, type PoolSlot, type PoolStats } from '@/api/pool'

defineOptions({ name: 'Pool' })

const POLL_INTERVAL = 5000
const HEARTBEAT_DEAD_SEC = 30

const loading = ref(false)
const slots = ref<PoolSlot[]>([])
const stats = ref<PoolStats | null>(null)
const now = ref(Date.now())
let timer: ReturnType<typeof setInterval> | null = null

const filter = reactive({ state: '' as string })

const filteredSlots = computed(() => {
  if (!filter.state) return slots.value
  return slots.value.filter((s) => s.state === filter.state)
})

function isHeartbeatStale(slot: PoolSlot): boolean {
  if (slot.state === 'DEAD') return true
  return now.value / 1000 - slot.last_heartbeat > HEARTBEAT_DEAD_SEC
}

function heartbeatAgo(slot: PoolSlot): string {
  const ago = Math.max(0, Math.floor(now.value / 1000 - slot.last_heartbeat))
  if (ago < 60) return `${ago}s 前`
  if (ago < 3600) return `${Math.floor(ago / 60)}m 前`
  return `${Math.floor(ago / 3600)}h 前`
}

function stateType(s: string): 'success' | 'warning' | 'danger' | 'info' {
  if (s === 'WARM') return 'success'
  if (s === 'ASSIGNED' || s === 'BUSY') return 'warning'
  if (s === 'DEAD' || s === 'DRAINING') return 'danger'
  return 'info'
}

function rowClass({ row }: { row: PoolSlot }): string {
  if (row.state === 'DEAD') return 'dead-row'
  if (isHeartbeatStale(row)) return 'stale-row'
  return ''
}

async function load() {
  loading.value = true
  try {
    const [list, s] = await Promise.all([
      listPoolSlots(),
      getPoolStats().catch(() => null),
    ])
    slots.value = list
    stats.value = s
    now.value = Date.now()
  } catch (err) {
    ElMessage.error(`加载失败: ${(err as Error).message}`)
    slots.value = []
  } finally {
    loading.value = false
  }
}

onMounted(() => {
  load()
  timer = setInterval(load, POLL_INTERVAL)
})

onUnmounted(() => {
  if (timer) clearInterval(timer)
})
</script>

<template>
  <div>
    <el-row :gutter="12">
      <el-col v-for="(count, state) in (stats?.by_state ?? {})" :key="state" :span="4">
        <el-card shadow="hover" class="stat-card">
          <div class="stat-label">{{ state }}</div>
          <div
            class="stat-value"
            :style="{ color: stateType(String(state)) === 'danger' ? '#f56c6c' : '#409eff' }"
          >
            {{ count }}
          </div>
        </el-card>
      </el-col>
      <el-col :span="4">
        <el-card shadow="hover" class="stat-card">
          <div class="stat-label">总计</div>
          <div class="stat-value" style="color: #303133">{{ stats?.total ?? 0 }}</div>
        </el-card>
      </el-col>
    </el-row>

    <el-card style="margin-top: 12px">
      <template #header>
        <div class="card-header">
          <span>
            <el-icon><Cellphone /></el-icon>
            模拟器槽位 (5s 轮询)
          </span>
          <div>
            <el-tag type="info" size="small" style="margin-right: 8px">心跳阈值 30s</el-tag>
            <el-button :icon="Refresh" :loading="loading" @click="load">刷新</el-button>
          </div>
        </div>
      </template>

      <el-form :inline="true" :model="filter" class="filter-form">
        <el-form-item label="状态">
          <el-select v-model="filter.state" placeholder="全部" clearable style="width: 160px">
            <el-option label="WARM (空闲)" value="WARM" />
            <el-option label="ASSIGNED (已分配)" value="ASSIGNED" />
            <el-option label="BUSY (使用中)" value="BUSY" />
            <el-option label="DRAINING (排空)" value="DRAINING" />
            <el-option label="DEAD (失联)" value="DEAD" />
          </el-select>
        </el-form-item>
      </el-form>

      <el-table v-loading="loading" :data="filteredSlots" stripe border :row-class-name="rowClass">
        <el-table-column prop="slot_id" label="Slot ID" min-width="140" />
        <el-table-column prop="adb_serial" label="ADB Serial" min-width="160">
          <template #default="{ row }">
            <code style="font-size: 12px">{{ row.adb_serial }}</code>
          </template>
        </el-table-column>
        <el-table-column prop="state" label="状态" width="120">
          <template #default="{ row }">
            <el-tag :type="stateType(row.state)" effect="dark">{{ row.state }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="user_id" label="所属用户" width="120">
          <template #default="{ row }">
            <span v-if="row.user_id">UID {{ row.user_id }}</span>
            <span v-else class="muted">-</span>
          </template>
        </el-table-column>
        <el-table-column prop="task_id" label="任务" width="160" show-overflow-tooltip>
          <template #default="{ row }">
            <span v-if="row.task_id" style="font-family: monospace; font-size: 12px">
              {{ row.task_id }}
            </span>
            <span v-else class="muted">-</span>
          </template>
        </el-table-column>
        <el-table-column label="心跳" width="140">
          <template #default="{ row }">
            <span :class="isHeartbeatStale(row) ? 'stale' : ''">
              {{ heartbeatAgo(row) }}
            </span>
          </template>
        </el-table-column>
        <el-table-column prop="notes" label="备注" min-width="120" show-overflow-tooltip />
      </el-table>
    </el-card>
  </div>
</template>

<style scoped>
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
.stat-card {
  text-align: center;
}
.stat-label {
  font-size: 12px;
  color: #909399;
}
.stat-value {
  font-size: 28px;
  font-weight: 600;
  margin-top: 4px;
}
.filter-form {
  margin-bottom: 12px;
}
.muted {
  color: #c0c4cc;
}
.stale {
  color: #e6a23c;
  font-weight: 600;
}
:deep(.dead-row) {
  background: #fef0f0 !important;
}
:deep(.dead-row td) {
  background: #fef0f0 !important;
}
:deep(.stale-row) {
  background: #fdf6ec !important;
}
:deep(.stale-row td) {
  background: #fdf6ec !important;
}
</style>
