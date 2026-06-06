<script setup lang="ts">
/**
 * 审计日志 (按 ADR 0006 §6 DSL 合规)
 * - 谁(actorId)在什么时候(createdAt)做了什么(action)对谁(targetUserId)
 * - 字段: actor / action / target / ip / userAgent
 * - 按 DSL 要求: 访问 Cookie 必须留痕
 */
import { onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { Refresh, Search } from '@element-plus/icons-vue'
import { listAuditLogs, type AuditLog } from '@/api/risk'

defineOptions({ name: 'AuditLog' })

const loading = ref(false)
const list = ref<AuditLog[]>([])
const total = ref(0)

const query = reactive({
  actorId: undefined as number | undefined,
  targetUserId: undefined as number | undefined,
  action: '',
  page: 0,
  size: 30,
})

const actionType = (a: string): 'success' | 'warning' | 'danger' | 'info' => {
  if (a === 'DELETE_USER') return 'danger'
  if (a.includes('COOKIE') || a.includes('VIEW')) return 'warning'
  if (a.includes('CHANGE') || a.includes('REFUND')) return 'warning'
  return 'info'
}

async function load() {
  loading.value = true
  try {
    const page = await listAuditLogs({
      actorId: query.actorId,
      targetUserId: query.targetUserId,
      action: query.action || undefined,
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
  query.actorId = undefined
  query.targetUserId = undefined
  query.action = ''
  query.page = 0
  load()
}

function handlePageChange(p: number) {
  query.page = p - 1
  load()
}

onMounted(load)
</script>

<template>
  <el-card>
    <template #header>
      <div class="card-header">
        <span>审计日志 (DSL 合规留痕)</span>
        <el-button :icon="Refresh" :loading="loading" @click="load">刷新</el-button>
      </div>
    </template>

    <el-form :inline="true" :model="query" class="filter-form">
      <el-form-item label="操作者 ID">
        <el-input
          v-model.number="query.actorId"
          placeholder="如 1 (admin) / 1001 (user)"
          clearable
          style="width: 160px"
        />
      </el-form-item>
      <el-form-item label="目标用户 ID">
        <el-input
          v-model.number="query.targetUserId"
          placeholder="被操作的用户"
          clearable
          style="width: 160px"
        />
      </el-form-item>
      <el-form-item label="动作">
        <el-input
          v-model="query.action"
          placeholder="如 VIEW_COOKIE / DELETE_USER"
          clearable
          style="width: 200px"
          @keyup.enter="handleSearch"
        />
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
      title="审计字段: actor (谁) / action (动作) / target (对谁) / ip / userAgent / createdAt"
      style="margin-bottom: 12px"
    />

    <el-table v-loading="loading" :data="list" stripe border>
      <el-table-column prop="id" label="ID" width="80" />
      <el-table-column prop="createdAt" label="时间" width="170" />
      <el-table-column prop="actorId" label="操作者" width="100">
        <template #default="{ row }">
          <span style="font-family: monospace">#{{ row.actorId }}</span>
        </template>
      </el-table-column>
      <el-table-column prop="actorNickname" label="昵称" min-width="120" show-overflow-tooltip />
      <el-table-column prop="action" label="动作" width="160">
        <template #default="{ row }">
          <el-tag :type="actionType(row.action)" effect="dark">{{ row.action }}</el-tag>
        </template>
      </el-table-column>
      <el-table-column prop="targetUserId" label="目标" width="100">
        <template #default="{ row }">
          <span v-if="row.targetUserId" style="font-family: monospace">
            UID {{ row.targetUserId }}
          </span>
          <span v-else class="muted">-</span>
        </template>
      </el-table-column>
      <el-table-column prop="ip" label="IP" width="140" show-overflow-tooltip>
        <template #default="{ row }">
          <code v-if="row.ip" style="font-size: 12px">{{ row.ip }}</code>
          <span v-else class="muted">-</span>
        </template>
      </el-table-column>
      <el-table-column prop="userAgent" label="UA" min-width="200" show-overflow-tooltip>
        <template #default="{ row }">
          <span v-if="row.userAgent" style="font-size: 12px; color: #606266">
            {{ row.userAgent }}
          </span>
          <span v-else class="muted">-</span>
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
