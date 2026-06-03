<script setup lang="ts">
/**
 * 订单详情 (按 ADR 0005 §5)
 * 基础信息 + 加购截图 (el-image 支持放大) + VLM 决策日志
 * 红线 1: 此页无任何"代付"按钮, 支付只能在小程序内人脸/密码
 */
import { onMounted, ref, computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { ArrowLeft } from '@element-plus/icons-vue'
import { getOrder, type OrderDetail } from '@/api/orders'

defineOptions({ name: 'OrderDetail' })

const route = useRoute()
const router = useRouter()

const orderId = computed(() => Number(route.params.id))
const userIdFromQuery = computed(() =>
  route.query.userId ? Number(route.query.userId) : undefined,
)

const loading = ref(false)
const order = ref<OrderDetail | null>(null)

const screenshotList = computed<string[]>(() => {
  if (!order.value?.screenshotUrl) return []
  return [order.value.screenshotUrl]
})

const hasOverspend = computed(() => {
  const logs = order.value?.vlmLogs ?? []
  return logs.some((l) => (l.cost ?? 0) > 0.1)
})

async function load() {
  loading.value = true
  try {
    order.value = await getOrder(orderId.value, userIdFromQuery.value)
  } catch (err) {
    ElMessage.error(`加载失败: ${(err as Error).message}`)
  } finally {
    loading.value = false
  }
}

function statusType(s: string): 'success' | 'warning' | 'danger' | 'info' {
  if (s === 'PAID' || s === 'COMPLETED') return 'success'
  if (s === 'FAILED' || s === 'EXPIRED') return 'danger'
  if (s === 'PENDING' || s === 'ADDED_TO_CART') return 'warning'
  return 'info'
}

function fmtItems(json: unknown): string {
  if (!json) return '[]'
  try {
    const arr = typeof json === 'string' ? JSON.parse(json) : json
    return JSON.stringify(arr, null, 2)
  } catch {
    return String(json)
  }
}

onMounted(load)
</script>

<template>
  <div v-loading="loading">
    <el-page-header :icon="ArrowLeft" content="返回订单列表" @back="router.back()" />

    <el-card v-if="order" style="margin-top: 12px">
      <template #header>
        <div class="card-header">
          <span>订单 #{{ order.id }}</span>
          <el-tag :type="statusType(order.status)" effect="dark">{{ order.status }}</el-tag>
        </div>
      </template>

      <el-descriptions :column="3" border>
        <el-descriptions-item label="用户 ID">{{ order.userId }}</el-descriptions-item>
        <el-descriptions-item label="商家 ID">
          <code>{{ order.merchantId }}</code>
        </el-descriptions-item>
        <el-descriptions-item label="商家名">{{ order.merchantName ?? '-' }}</el-descriptions-item>
        <el-descriptions-item label="金额">
          <span style="color: #e6a23c; font-weight: 600">¥{{ order.totalAmount ?? '-' }}</span>
        </el-descriptions-item>
        <el-descriptions-item label="过期时间">{{ order.expireAt ?? '-' }}</el-descriptions-item>
        <el-descriptions-item label="创建时间">{{ order.createdAt }}</el-descriptions-item>
        <el-descriptions-item label="微信 prepay_id">
          <code style="font-size: 12px">{{ order.wxPrepayId ?? '-' }}</code>
        </el-descriptions-item>
        <el-descriptions-item label="微信 transaction_id">
          <code style="font-size: 12px">{{ order.wxTransactionId ?? '-' }}</code>
        </el-descriptions-item>
        <el-descriptions-item label="更新时间">{{ order.updatedAt }}</el-descriptions-item>
      </el-descriptions>
    </el-card>

    <el-row :gutter="12" style="margin-top: 12px">
      <el-col :span="12">
        <el-card>
          <template #header>加购截图</template>
          <el-image
            v-if="screenshotList.length"
            :src="screenshotList[0]"
            :preview-src-list="screenshotList"
            :preview-teleported="true"
            fit="contain"
            style="width: 100%; max-height: 400px"
          />
          <el-empty v-else description="暂无截图" :image-size="80" />
          <el-alert type="info" :closable="false" show-icon style="margin-top: 8px">
            <template #title>点击图片可放大预览</template>
          </el-alert>
        </el-card>
      </el-col>

      <el-col :span="12">
        <el-card>
          <template #header>菜品明细</template>
          <pre class="items-json">{{ fmtItems(order?.items) }}</pre>
        </el-card>
      </el-col>
    </el-row>

    <el-card style="margin-top: 12px">
      <template #header>
        <div class="card-header">
          <span>VLM 决策日志</span>
          <el-tag type="info" size="small">按 ADR 阶段 2 §3</el-tag>
        </div>
      </template>
      <div v-if="order?.vlmLogs?.length">
        <el-timeline>
          <el-timeline-item
            v-for="(log, idx) in order.vlmLogs"
            :key="idx"
            :timestamp="log.timestamp"
            placement="top"
            :type="log.cost && log.cost > 0.1 ? 'danger' : 'primary'"
          >
            <el-card shadow="never">
              <div class="log-row">
                <strong>步骤:</strong> <code>{{ log.step }}</code>
                <span v-if="log.cost !== undefined" class="cost">
                  ¥{{ log.cost.toFixed(4) }}
                </span>
              </div>
              <div class="log-block">
                <div class="log-label">Prompt</div>
                <pre>{{ log.prompt }}</pre>
              </div>
              <div class="log-block">
                <div class="log-label">Response</div>
                <pre>{{ log.response }}</pre>
              </div>
            </el-card>
          </el-timeline-item>
        </el-timeline>
        <el-alert
          v-if="hasOverspend"
          type="warning"
          :closable="false"
          show-icon
          title="VLM 单订单花费超 ¥0.1, 违反红线 2"
          style="margin-top: 8px"
        />
      </div>
      <el-empty v-else description="该订单无 VLM 调用" :image-size="60" />
    </el-card>

    <el-card style="margin-top: 12px">
      <template #header>支付相关 (红线 1: Agent 永不代付)</template>
      <el-alert
        type="warning"
        :closable="false"
        show-icon
        title="此订单的支付只能在小程序内由用户人脸/密码完成, 后台无权代扣"
      />
    </el-card>
  </div>
</template>

<style scoped>
.card-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
}
.items-json {
  font-size: 12px;
  background: #fafafa;
  padding: 8px;
  border-radius: 4px;
  max-height: 320px;
  overflow: auto;
  margin: 0;
}
.log-row {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-bottom: 6px;
}
.cost {
  margin-left: auto;
  color: #e6a23c;
  font-family: monospace;
}
.log-block {
  margin-top: 6px;
}
.log-label {
  font-size: 12px;
  color: #909399;
  margin-bottom: 2px;
}
.log-block pre {
  font-size: 12px;
  background: #fafafa;
  padding: 6px 8px;
  border-radius: 4px;
  margin: 0;
  white-space: pre-wrap;
  word-break: break-all;
  max-height: 200px;
  overflow: auto;
}
</style>
