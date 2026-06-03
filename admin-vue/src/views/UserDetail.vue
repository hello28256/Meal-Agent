<script setup lang="ts">
/**
 * 用户详情 (按 ADR 0005 §1 + §5)
 * 偏好 + 历史订单 + 调度列表 + 美团账号状态
 */
import { onMounted, ref, computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { ArrowLeft } from '@element-plus/icons-vue'
import { getUser, type UserDetail } from '@/api/users'
import { listOrders, type Order } from '@/api/orders'
import { listSchedules, type ScheduleJob } from '@/api/schedules'

defineOptions({ name: 'UserDetail' })

const route = useRoute()
const router = useRouter()

const userId = computed(() => Number(route.params.id))
const loading = ref(false)
const detail = ref<UserDetail | null>(null)
const orders = ref<Order[]>([])
const schedules = ref<ScheduleJob[]>([])

async function load() {
  loading.value = true
  try {
    detail.value = await getUser(userId.value)
    // 拉该用户订单 + 调度 (admin 视角, X-User-Id 头)
    const [o, s] = await Promise.all([
      listOrders({ userId: userId.value, page: 0, size: 10 }).catch(() => ({
        content: [],
        totalElements: 0,
        totalPages: 0,
        number: 0,
        size: 0,
      })),
      listSchedules({ userId: userId.value }).catch(() => []),
    ])
    orders.value = (o as { content: Order[] }).content ?? []
    schedules.value = (s as ScheduleJob[]) ?? []
  } catch (err) {
    ElMessage.error(`加载失败: ${(err as Error).message}`)
  } finally {
    loading.value = false
  }
}

function gotoOrder(id: number) {
  router.push({ name: 'order-detail', params: { id }, query: { userId: userId.value } })
}

function fmtCron(cron: string) {
  return cron || '-'
}

onMounted(load)
</script>

<template>
  <div v-loading="loading">
    <el-page-header :icon="ArrowLeft" content="返回用户列表" @back="router.back()" />

    <el-card v-if="detail" style="margin-top: 12px">
      <template #header>
        <div class="header-row">
          <el-avatar :src="detail.avatarUrl ?? ''" :size="48">
            {{ detail.nickname?.charAt(0) ?? 'U' }}
          </el-avatar>
          <div>
            <div class="title">{{ detail.nickname || `用户 #${detail.id}` }}</div>
            <div class="sub">
              <el-tag :type="detail.role === 'ADMIN' ? 'danger' : 'info'" size="small">
                {{ detail.role }}
              </el-tag>
              <el-tag
                :type="detail.status === 'ACTIVE' ? 'success' : 'danger'"
                size="small"
                style="margin-left: 6px"
              >
                {{ detail.status }}
              </el-tag>
            </div>
          </div>
        </div>
      </template>

      <el-descriptions :column="3" border>
        <el-descriptions-item label="用户 ID">{{ detail.id }}</el-descriptions-item>
        <el-descriptions-item label="unionid">
          <span style="font-family: monospace; font-size: 12px">{{ detail.unionid ?? '-' }}</span>
        </el-descriptions-item>
        <el-descriptions-item label="小程序 openid">
          <span style="font-family: monospace; font-size: 12px">{{
            detail.miniappOpenid ?? '-'
          }}</span>
        </el-descriptions-item>
        <el-descriptions-item label="注册时间">{{ detail.createdAt }}</el-descriptions-item>
      </el-descriptions>
    </el-card>

    <el-row :gutter="12" style="margin-top: 12px">
      <el-col :span="12">
        <el-card>
          <template #header>口味偏好</template>
          <div v-if="detail?.preference">
            <p>
              <strong>预算上限:</strong>
              <span style="color: #e6a23c; margin-left: 8px">
                ¥{{ detail.preference.budgetMax ?? '-' }}
              </span>
            </p>
            <p>
              <strong>忌口 / 标签:</strong>
              <el-tag
                v-for="t in detail.preference.tasteTags ?? []"
                :key="t"
                style="margin: 2px"
                size="small"
              >
                {{ t }}
              </el-tag>
              <span v-if="!detail.preference.tasteTags?.length" class="muted">无</span>
            </p>
            <p>
              <strong>不吃的店:</strong>
              <el-tag
                v-for="m in detail.preference.avoidMerchants ?? []"
                :key="m"
                type="warning"
                style="margin: 2px"
                size="small"
              >
                {{ m }}
              </el-tag>
              <span v-if="!detail.preference.avoidMerchants?.length" class="muted">无</span>
            </p>
            <p>
              <strong>送餐地址:</strong>
              <span style="margin-left: 8px">{{
                detail.preference.deliveryAddr ?? '-'
              }}</span>
            </p>
          </div>
          <el-empty v-else description="未设置" :image-size="60" />
        </el-card>
      </el-col>

      <el-col :span="12">
        <el-card>
          <template #header>美团账号状态</template>
          <div v-if="detail?.meituanAccount">
            <p>
              <strong>状态:</strong>
              <el-tag
                :type="detail.meituanAccount.status === 'ACTIVE' ? 'success' : 'danger'"
                effect="dark"
                style="margin-left: 8px"
              >
                {{ detail.meituanAccount.status }}
              </el-tag>
            </p>
            <p>
              <strong>Cookie 过期:</strong>
              <span style="margin-left: 8px">{{
                detail.meituanAccount.expiresAt ?? '-'
              }}</span>
            </p>
            <p>
              <strong>最近登录:</strong>
              <span style="margin-left: 8px">{{
                detail.meituanAccount.lastLoginAt ?? '-'
              }}</span>
            </p>
            <el-alert
              type="info"
              :closable="false"
              show-icon
              style="margin-top: 8px"
            >
              <template #title>Cookie 已 AES-GCM 加密存储, 后端不会明文落盘</template>
            </el-alert>
          </div>
          <el-empty v-else description="未授权" :image-size="60" />
        </el-card>
      </el-col>
    </el-row>

    <el-card style="margin-top: 12px">
      <template #header>历史订单 (近 10 单)</template>
      <el-table v-if="orders.length" :data="orders" stripe>
        <el-table-column prop="id" label="订单 ID" width="100" />
        <el-table-column prop="merchantName" label="商家" min-width="160" show-overflow-tooltip />
        <el-table-column prop="status" label="状态" width="120">
          <template #default="{ row }">
            <el-tag :type="row.status === 'FAILED' ? 'danger' : 'info'" size="small">
              {{ row.status }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="totalAmount" label="金额" width="100">
          <template #default="{ row }">¥{{ row.totalAmount ?? '-' }}</template>
        </el-table-column>
        <el-table-column prop="createdAt" label="创建时间" width="180" />
        <el-table-column label="操作" width="80" fixed="right">
          <template #default="{ row }">
            <el-button text type="primary" @click="gotoOrder(row.id)">详情</el-button>
          </template>
        </el-table-column>
      </el-table>
      <el-empty v-else description="暂无订单" :image-size="60" />
    </el-card>

    <el-card style="margin-top: 12px">
      <template #header>调度列表</template>
      <el-table v-if="schedules.length" :data="schedules" stripe>
        <el-table-column prop="id" label="ID" width="80" />
        <el-table-column prop="name" label="名称" min-width="120" />
        <el-table-column label="cron" min-width="180">
          <template #default="{ row }">
            <code style="font-size: 12px">{{ fmtCron(row.cronExpr) }}</code>
          </template>
        </el-table-column>
        <el-table-column prop="mealType" label="餐别" width="80" />
        <el-table-column prop="enabled" label="启用" width="80">
          <template #default="{ row }">
            <el-tag :type="row.enabled ? 'success' : 'info'" size="small">
              {{ row.enabled ? 'ON' : 'OFF' }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="nextFireTime" label="下次触发" width="180" />
      </el-table>
      <el-empty v-else description="暂无调度" :image-size="60" />
    </el-card>
  </div>
</template>

<style scoped>
.header-row {
  display: flex;
  align-items: center;
  gap: 12px;
}
.title {
  font-size: 18px;
  font-weight: 600;
}
.sub {
  margin-top: 4px;
}
.muted {
  color: #909399;
  font-size: 12px;
  margin-left: 4px;
}
</style>
