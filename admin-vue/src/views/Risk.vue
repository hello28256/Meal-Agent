<script setup lang="ts">
/**
 * 账号健康度看板 (按 ADR 0006 §4 美团风控)
 * - 5s 轮询, 异常用户标红
 * - HEALTHY/RISKY/CRITICAL 3 档
 * - 手动重置冷却 / 强制冷却
 */
import { onMounted, onUnmounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Refresh, RefreshLeft, Lock } from '@element-plus/icons-vue'
import {
  listAccountHealth,
  resetCooldown,
  forceCool,
  type AccountHealth,
  type Health,
} from '@/api/risk'

defineOptions({ name: 'Risk' })

const POLL_INTERVAL = 5000
const loading = ref(false)
const list = ref<AccountHealth[]>([])
const total = ref(0)
let timer: ReturnType<typeof setInterval> | null = null

const query = reactive({
  health: '' as '' | Health,
  page: 0,
  size: 20,
})

// 4 个汇总卡
const counts = ref({ HEALTHY: 0, RISKY: 0, CRITICAL: 0, COOLDOWN: 0 })

const healthType = (h: string) => {
  if (h === 'HEALTHY') return 'success'
  if (h === 'RISKY') return 'warning'
  if (h === 'CRITICAL') return 'danger'
  return 'info'
}

function rowClass({ row }: { row: AccountHealth }): string {
  if (row.health === 'CRITICAL') return 'critical-row'
  if (row.health === 'RISKY') return 'risky-row'
  return ''
}

async function load() {
  loading.value = true
  try {
    const page = await listAccountHealth({
      health: query.health || undefined,
      page: query.page,
      size: 200, // 全量拉, 用于顶部 4 个汇总
    })
    const items = page.content ?? []
    list.value = items
    total.value = page.totalElements ?? 0
    counts.value = {
      HEALTHY: items.filter((i) => i.health === 'HEALTHY').length,
      RISKY: items.filter((i) => i.health === 'RISKY').length,
      CRITICAL: items.filter((i) => i.health === 'CRITICAL').length,
      COOLDOWN: items.filter((i) => i.cooldownUntil !== null).length,
    }
  } catch (err) {
    ElMessage.error(`加载失败: ${(err as Error).message}`)
    list.value = []
  } finally {
    loading.value = false
  }
}

function handleSearch() {
  query.page = 0
  load()
}

function handleReset() {
  query.health = ''
  query.page = 0
  load()
}

function handlePageChange(p: number) {
  query.page = p - 1
  load()
}

async function handleResetCooldown(row: AccountHealth) {
  try {
    await ElMessageBox.confirm(
      `重置用户 #${row.userId} 的风控冷却?`,
      '重置冷却',
      { type: 'warning' },
    )
  } catch {
    return
  }
  try {
    await resetCooldown(row.userId)
    ElMessage.success('已重置')
    await load()
  } catch (e) {
    ElMessage.error(`重置失败: ${(e as Error).message}`)
  }
}

async function handleForceCool(row: AccountHealth) {
  try {
    const { value } = await ElMessageBox.prompt(
      `对用户 #${row.userId} 强制冷却, 小时数?`,
      '强制冷却',
      {
        inputPlaceholder: '小时数, 如 24',
        inputValue: '24',
        inputPattern: /^\d+$/,
        inputErrorMessage: '请输入正整数',
      },
    )
    await forceCool(row.userId, Number(value))
    ElMessage.success(`已强制冷却 ${value} 小时`)
    await load()
  } catch (e) {
    if (e === 'cancel' || (e as Error).message?.includes('prompt')) return
    ElMessage.error(`强制冷却失败: ${(e as Error).message}`)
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
      <el-col :span="6">
        <el-card shadow="hover" class="metric-card">
          <div class="metric-label">HEALTHY 健康</div>
          <div class="metric-value ok">{{ counts.HEALTHY }}</div>
        </el-card>
      </el-col>
      <el-col :span="6">
        <el-card shadow="hover" class="metric-card">
          <div class="metric-label">RISKY 风险</div>
          <div class="metric-value warn">{{ counts.RISKY }}</div>
        </el-card>
      </el-col>
      <el-col :span="6">
        <el-card shadow="hover" class="metric-card">
          <div class="metric-label">CRITICAL 危急</div>
          <div class="metric-value fail">{{ counts.CRITICAL }}</div>
        </el-card>
      </el-col>
      <el-col :span="6">
        <el-card shadow="hover" class="metric-card">
          <div class="metric-label">冷却中</div>
          <div class="metric-value">{{ counts.COOLDOWN }}</div>
        </el-card>
      </el-col>
    </el-row>

    <el-card style="margin-top: 12px">
      <template #header>
        <div class="card-header">
          <span>账号健康度 (5s 轮询)</span>
          <el-button :icon="Refresh" :loading="loading" @click="load">刷新</el-button>
        </div>
      </template>

      <el-form :inline="true" :model="query" class="filter-form">
        <el-form-item label="健康度">
          <el-select v-model="query.health" placeholder="全部" clearable style="width: 160px">
            <el-option label="HEALTHY" value="HEALTHY" />
            <el-option label="RISKY" value="RISKY" />
            <el-option label="CRITICAL" value="CRITICAL" />
          </el-select>
        </el-form-item>
        <el-form-item>
          <el-button type="primary" @click="handleSearch">查询</el-button>
          <el-button @click="handleReset">重置</el-button>
        </el-form-item>
      </el-form>

      <el-alert
        type="warning"
        :closable="false"
        show-icon
        title="阈值: 异常 > 3/天 = RISKY (24h 冷却, 频率 50%) / > 5/天 = CRITICAL (7d 冷却, 建议换美团号)"
        style="margin-bottom: 12px"
      />

      <el-table v-loading="loading" :data="list" stripe border :row-class-name="rowClass">
        <el-table-column prop="userId" label="用户" width="100">
          <template #default="{ row }">
            <span style="font-family: monospace">UID {{ row.userId }}</span>
          </template>
        </el-table-column>
        <el-table-column prop="userNickname" label="昵称" min-width="120" show-overflow-tooltip />
        <el-table-column prop="health" label="健康度" width="120">
          <template #default="{ row }">
            <el-tag :type="healthType(row.health)" effect="dark">{{ row.health }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="anomaly7d" label="7d 异常" width="100" sortable />
        <el-table-column prop="captcha7d" label="7d 验证码" width="110" sortable />
        <el-table-column prop="loginFail7d" label="7d 登录失败" width="120" sortable />
        <el-table-column prop="cartSuccess7d" label="7d 加购成功" width="120" sortable />
        <el-table-column prop="cooldownUntil" label="冷却至" min-width="170">
          <template #default="{ row }">
            <span v-if="row.cooldownUntil" style="color: #e6a23c">
              {{ row.cooldownUntil }}
            </span>
            <span v-else class="muted">-</span>
          </template>
        </el-table-column>
        <el-table-column prop="updatedAt" label="更新时间" width="170" />
        <el-table-column label="操作" width="220" fixed="right">
          <template #default="{ row }">
            <el-button
              text
              type="primary"
              :icon="RefreshLeft"
              @click="handleResetCooldown(row as AccountHealth)"
            >
              重置冷却
            </el-button>
            <el-button text type="warning" :icon="Lock" @click="handleForceCool(row as AccountHealth)">
              强制冷却
            </el-button>
          </template>
        </el-table-column>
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
.metric-value.fail {
  color: #f56c6c;
}
.filter-form {
  margin-bottom: 12px;
}
.muted {
  color: #c0c4cc;
}
:deep(.critical-row) {
  background: #fef0f0 !important;
}
:deep(.critical-row td) {
  background: #fef0f0 !important;
}
:deep(.risky-row) {
  background: #fdf6ec !important;
}
:deep(.risky-row td) {
  background: #fdf6ec !important;
}
</style>
