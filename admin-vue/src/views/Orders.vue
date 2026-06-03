<script setup lang="ts">
/**
 * 订单列表 (按 ADR 0005 §5)
 * 状态筛选 + 异常标红 (FAILED / EXPIRED)
 */
import { onMounted, reactive, ref } from 'vue'
import { useRouter, useRoute } from 'vue-router'
import { ElMessage } from 'element-plus'
import { Search, Refresh, Picture } from '@element-plus/icons-vue'
import { listOrders, type Order } from '@/api/orders'

defineOptions({ name: 'Orders' })

const router = useRouter()
const route = useRoute()

const loading = ref(false)
const list = ref<Order[]>([])
const total = ref(0)

const ABNORMAL_STATUSES = new Set(['FAILED', 'EXPIRED'])

const query = reactive({
  userId: route.query.userId ? Number(route.query.userId) : (undefined as number | undefined),
  status: '' as string,
  page: 0,
  size: 20,
})

async function load() {
  loading.value = true
  try {
    const page = await listOrders({
      userId: query.userId,
      status: query.status || undefined,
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
  query.userId = undefined
  query.status = ''
  query.page = 0
  load()
}

function handlePageChange(p: number) {
  query.page = p - 1
  load()
}

function gotoDetail(row: Order) {
  router.push({
    name: 'order-detail',
    params: { id: row.id },
    query: row.userId ? { userId: row.userId } : undefined,
  })
}

function rowClassName({ row }: { row: Order }): string {
  return ABNORMAL_STATUSES.has(row.status) ? 'abnormal-row' : ''
}

function statusType(s: string): 'success' | 'warning' | 'danger' | 'info' {
  if (s === 'PAID' || s === 'COMPLETED') return 'success'
  if (s === 'FAILED' || s === 'EXPIRED') return 'danger'
  if (s === 'PENDING' || s === 'ADDED_TO_CART') return 'warning'
  return 'info'
}

onMounted(load)
</script>

<template>
  <el-card>
    <template #header>
      <div class="card-header">
        <span>订单监控</span>
        <el-button :icon="Refresh" :loading="loading" @click="load">刷新</el-button>
      </div>
    </template>

    <el-form :inline="true" :model="query" class="filter-form">
      <el-form-item label="用户 ID">
        <el-input
          v-model.number="query.userId"
          placeholder="留空查全部"
          clearable
          style="width: 160px"
        />
      </el-form-item>
      <el-form-item label="状态">
        <el-select v-model="query.status" placeholder="全部" clearable style="width: 160px">
          <el-option label="待处理" value="PENDING" />
          <el-option label="已加购" value="ADDED_TO_CART" />
          <el-option label="已确认" value="CONFIRMED" />
          <el-option label="已支付" value="PAID" />
          <el-option label="已完成" value="COMPLETED" />
          <el-option label="失败" value="FAILED" />
          <el-option label="已过期" value="EXPIRED" />
        </el-select>
      </el-form-item>
      <el-form-item>
        <el-button type="primary" :icon="Search" @click="handleSearch">查询</el-button>
        <el-button @click="handleReset">重置</el-button>
      </el-form-item>
    </el-form>

    <el-table
      v-loading="loading"
      :data="list"
      stripe
      border
      :row-class-name="rowClassName"
    >
      <el-table-column prop="id" label="ID" width="80" />
      <el-table-column prop="userId" label="用户" width="80" />
      <el-table-column
        prop="merchantName"
        label="商家"
        min-width="160"
        show-overflow-tooltip
      />
      <el-table-column label="金额" width="100">
        <template #default="{ row }">¥{{ row.totalAmount ?? '-' }}</template>
      </el-table-column>
      <el-table-column prop="status" label="状态" width="120">
        <template #default="{ row }">
          <el-tag :type="statusType(row.status)" effect="dark">{{ row.status }}</el-tag>
        </template>
      </el-table-column>
      <el-table-column label="有截图" width="80" align="center">
        <template #default="{ row }">
          <el-icon v-if="row.screenshotUrl" color="#67c23a"><Picture /></el-icon>
          <span v-else class="muted">-</span>
        </template>
      </el-table-column>
      <el-table-column prop="createdAt" label="创建时间" width="180" />
      <el-table-column label="操作" width="80" fixed="right">
        <template #default="{ row }">
          <el-button text type="primary" @click="gotoDetail(row)">详情</el-button>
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
:deep(.abnormal-row) {
  background: #fef0f0 !important;
}
:deep(.abnormal-row td) {
  background: #fef0f0 !important;
}
</style>
