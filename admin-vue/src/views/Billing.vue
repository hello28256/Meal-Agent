<script setup lang="ts">
/**
 * 订阅管理 (按 ADR 0006 §3 订阅制计费)
 * - 全量用户订阅列表
 * - 套餐变更 (FREE/PRO/TEAM)
 * - 管理员代退款 (按 7 天无理由规则)
 */
import { onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Refresh, Search, Edit, Money } from '@element-plus/icons-vue'
import {
  listSubscriptions,
  changeSubscription,
  refundUser,
  type SubscriptionRow,
  type BillingPlan,
} from '@/api/billing'

defineOptions({ name: 'Billing' })

const loading = ref(false)
const list = ref<SubscriptionRow[]>([])
const total = ref(0)

const query = reactive({
  plan: '' as '' | BillingPlan,
  page: 0,
  size: 20,
})

const planType = (p: string) => {
  if (p === 'TEAM') return 'danger'
  if (p === 'PRO') return 'warning'
  return 'info'
}

const sourceType = (s: string | null) => {
  if (s === 'PAY') return 'success'
  if (s === 'CARD') return 'warning'
  if (s === 'TRIAL') return 'info'
  return 'info'
}

async function load() {
  loading.value = true
  try {
    const page = await listSubscriptions({
      plan: query.plan || undefined,
      page: query.page,
      size: query.size,
    })
    list.value = page.content ?? []
    total.value = page.totalElements ?? 0
  } catch (err) {
    ElMessage.error(`加载失败: ${(err as Error).message}`)
    list.value = []
    total.value = 0
  } finally {
    loading.value = false
  }
}

function handleSearch() {
  query.page = 0
  load()
}

function handleReset() {
  query.plan = ''
  query.page = 0
  load()
}

function handlePageChange(p: number) {
  query.page = p - 1
  load()
}

async function handleChangePlan(row: SubscriptionRow) {
  try {
    const { value } = await ElMessageBox.prompt(
      `将用户 #${row.userId} 的套餐改为 PRO / TEAM? 输入天数 (默认 30):`,
      '变更套餐',
      {
        inputPlaceholder: '天数, 如 30 / 90 / 365',
        inputValue: '30',
        inputPattern: /^\d+$/,
        inputErrorMessage: '请输入正整数',
      },
    )
    const days = Number(value)
    const { value: plan } = await ElMessageBox.prompt(
      '选择新套餐 (PRO 或 TEAM):',
      '选择套餐',
      {
        inputPlaceholder: 'PRO / TEAM',
        inputPattern: /^(PRO|TEAM)$/,
        inputErrorMessage: '请输入 PRO 或 TEAM',
      },
    )
    await changeSubscription(row.userId, plan as BillingPlan, days)
    ElMessage.success(`已变更用户 #${row.userId} 为 ${plan} (${days} 天)`)
    await load()
  } catch (e) {
    if (e === 'cancel' || (e as Error).message?.includes('prompt')) return
    ElMessage.error(`变更失败: ${(e as Error).message}`)
  }
}

async function handleRefund(row: SubscriptionRow) {
  try {
    const { value: reason } = await ElMessageBox.prompt(
      `为用户 #${row.userId} 发起退款, 原因?`,
      '退款',
      {
        inputPattern: /\S+/,
        inputErrorMessage: '原因不能为空',
      },
    )
    const result = await refundUser(row.userId, reason)
    ElMessage.success(`已退款 ¥${result.refundYuan}`)
    await load()
  } catch (e) {
    if (e === 'cancel') return
    ElMessage.error(`退款失败: ${(e as Error).message}`)
  }
}

onMounted(load)
</script>

<template>
  <el-card>
    <template #header>
      <div class="card-header">
        <span>用户订阅管理</span>
        <el-button :icon="Refresh" :loading="loading" @click="load">刷新</el-button>
      </div>
    </template>

    <el-form :inline="true" :model="query" class="filter-form">
      <el-form-item label="套餐">
        <el-select v-model="query.plan" placeholder="全部" clearable style="width: 140px">
          <el-option label="FREE" value="FREE" />
          <el-option label="PRO" value="PRO" />
          <el-option label="TEAM" value="TEAM" />
        </el-select>
      </el-form-item>
      <el-form-item>
        <el-button type="primary" :icon="Search" @click="handleSearch">查询</el-button>
        <el-button @click="handleReset">重置</el-button>
      </el-form-item>
    </el-form>

    <el-alert
      type="info"
      :closable="false"
      show-icon
      title="按 ADR 0006: 7 天无理由退款 / 7 天后按剩余天数比例退 / 卡密不退款"
      style="margin-bottom: 12px"
    />

    <el-table v-loading="loading" :data="list" stripe border>
      <el-table-column prop="id" label="ID" width="80" />
      <el-table-column prop="userId" label="用户" width="80">
        <template #default="{ row }">
          <span style="font-family: monospace">UID {{ row.userId }}</span>
        </template>
      </el-table-column>
      <el-table-column prop="userNickname" label="昵称" min-width="120" show-overflow-tooltip />
      <el-table-column prop="plan" label="套餐" width="100">
        <template #default="{ row }">
          <el-tag :type="planType(row.plan)" effect="dark">{{ row.plan }}</el-tag>
        </template>
      </el-table-column>
      <el-table-column prop="source" label="来源" width="100">
        <template #default="{ row }">
          <el-tag v-if="row.source" :type="sourceType(row.source)" effect="plain">
            {{ row.source }}
          </el-tag>
          <span v-else class="muted">-</span>
        </template>
      </el-table-column>
      <el-table-column prop="startedAt" label="开始时间" width="170" />
      <el-table-column prop="expiresAt" label="到期时间" width="170">
        <template #default="{ row }">
          <span v-if="row.expiresAt">{{ row.expiresAt }}</span>
          <span v-else class="muted">永久</span>
        </template>
      </el-table-column>
      <el-table-column prop="createdAt" label="创建时间" width="170" />
      <el-table-column label="操作" width="220" fixed="right">
        <template #default="{ row }">
          <el-button text type="primary" :icon="Edit" @click="handleChangePlan(row as SubscriptionRow)">
            变更
          </el-button>
          <el-button
            v-if="row.plan !== 'FREE'"
            text
            type="warning"
            :icon="Money"
            @click="handleRefund(row as SubscriptionRow)"
          >
            退款
          </el-button>
        </template>
      </el-table-column>
    </el-table>

    <el-pagination
      v-model:current-page="query.page"
      :page-size="query.size"
      :total="total"
      layout="total, prev, pager, next, jumper"
      background
      style="margin-top: 12px; justify-content: flex-end"
      @current-change="handlePageChange"
    />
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
.muted {
  color: #c0c4cc;
}
</style>
