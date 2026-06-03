<script setup lang="ts">
/**
 * 调度看板 (按 ADR 0005 §3)
 * 5s 轮询 Quartz 任务列表 + 暂停/恢复
 * 多租户: 默认只看自己; 管理员可填 userId 看别人
 */
import { onMounted, onUnmounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Refresh, VideoPlay, VideoPause } from '@element-plus/icons-vue'
import {
  listSchedules,
  pauseSchedule,
  resumeSchedule,
  type ScheduleJob,
} from '@/api/schedules'

defineOptions({ name: 'Schedules' })

const POLL_INTERVAL = 5000
const loading = ref(false)
const list = ref<ScheduleJob[]>([])
let timer: ReturnType<typeof setInterval> | null = null

const query = reactive({
  userId: undefined as number | undefined,
  enabled: undefined as boolean | undefined,
})

async function load() {
  loading.value = true
  try {
    list.value = await listSchedules({
      userId: query.userId,
      enabled: query.enabled,
    })
  } catch (err) {
    ElMessage.error(`加载失败: ${(err as Error).message}`)
    list.value = []
  } finally {
    loading.value = false
  }
}

function handleSearch() {
  load()
}

function handleReset() {
  query.userId = undefined
  query.enabled = undefined
  load()
}

async function handlePause(row: ScheduleJob) {
  try {
    await ElMessageBox.confirm(`确定暂停 "${row.name}" ?`, '提示', { type: 'warning' })
  } catch {
    return
  }
  try {
    await pauseSchedule(row.id, row.userId)
    ElMessage.success('已暂停')
    load()
  } catch (e) {
    ElMessage.error(`暂停失败: ${(e as Error).message}`)
  }
}

async function handleResume(row: ScheduleJob) {
  try {
    await resumeSchedule(row.id, row.userId)
    ElMessage.success('已恢复')
    load()
  } catch (e) {
    ElMessage.error(`恢复失败: ${(e as Error).message}`)
  }
}

function fmtCron(cron: string) {
  return cron || '-'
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
  <el-card>
    <template #header>
      <div class="card-header">
        <span>调度看板 (Quartz 任务)</span>
        <div>
          <el-tag type="info" size="small" style="margin-right: 8px">5s 自动刷新</el-tag>
          <el-button :icon="Refresh" :loading="loading" @click="load">手动刷新</el-button>
        </div>
      </div>
    </template>

    <el-form :inline="true" :model="query" class="filter-form">
      <el-form-item label="用户 ID">
        <el-input
          v-model.number="query.userId"
          placeholder="留空查自己"
          clearable
          style="width: 160px"
        />
      </el-form-item>
      <el-form-item label="状态">
        <el-select v-model="query.enabled" placeholder="全部" clearable style="width: 120px">
          <el-option label="启用" :value="true" />
          <el-option label="禁用" :value="false" />
        </el-select>
      </el-form-item>
      <el-form-item>
        <el-button type="primary" @click="handleSearch">查询</el-button>
        <el-button @click="handleReset">重置</el-button>
      </el-form-item>
    </el-form>

    <el-table v-loading="loading" :data="list" stripe border>
      <el-table-column prop="id" label="ID" width="80" />
      <el-table-column prop="userId" label="用户" width="80" />
      <el-table-column prop="name" label="任务名" min-width="140" show-overflow-tooltip />
      <el-table-column label="cron" min-width="180">
        <template #default="{ row }">
          <code style="font-size: 12px">{{ fmtCron(row.cronExpr) }}</code>
        </template>
      </el-table-column>
      <el-table-column prop="mealType" label="餐别" width="80" />
      <el-table-column prop="enabled" label="状态" width="100">
        <template #default="{ row }">
          <el-tag :type="row.enabled ? 'success' : 'info'" effect="dark">
            {{ row.enabled ? 'ENABLED' : 'PAUSED' }}
          </el-tag>
        </template>
      </el-table-column>
      <el-table-column prop="nextFireTime" label="下次触发" width="180" />
      <el-table-column prop="lastFireTime" label="上次触发" width="180" />
      <el-table-column label="操作" width="160" fixed="right">
        <template #default="{ row }">
          <el-button
            v-if="row.enabled"
            text
            type="warning"
            :icon="VideoPause"
            @click="handlePause(row)"
          >
            暂停
          </el-button>
          <el-button v-else text type="success" :icon="VideoPlay" @click="handleResume(row)">
            恢复
          </el-button>
        </template>
      </el-table-column>
    </el-table>
  </el-card>
</template>

<style scoped>
.card-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
}
.filter-form {
  margin-bottom: 12px;
}
</style>
