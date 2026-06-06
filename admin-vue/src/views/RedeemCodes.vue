<script setup lang="ts">
/**
 * 卡密管理 (按 ADR 0006 §3 兑换卡密)
 * - 批量生成 (选套餐 + 天数 + 数量)
 * - 列表 (按状态/套餐过滤)
 * - 作废 (VOIDED 状态, 已用不可作废)
 */
import { onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Plus, Refresh, Search, Close, CopyDocument } from '@element-plus/icons-vue'
import {
  listRedeemCodes,
  generateRedeemCodes,
  voidRedeemCode,
  type RedeemCode,
  type BillingPlan,
} from '@/api/billing'

defineOptions({ name: 'RedeemCodes' })

const loading = ref(false)
const list = ref<RedeemCode[]>([])
const total = ref(0)

const query = reactive({
  plan: '' as '' | BillingPlan,
  status: '' as '' | RedeemCode['status'],
  page: 0,
  size: 20,
})

// 生成表单
const genVisible = ref(false)
const genForm = reactive({
  plan: 'PRO' as BillingPlan,
  durationDays: 30,
  count: 10,
})
const genLoading = ref(false)
const generatedCodes = ref<string[]>([])

const statusType = (s: string) => {
  if (s === 'UNUSED') return 'success'
  if (s === 'USED') return 'info'
  if (s === 'EXPIRED') return 'warning'
  if (s === 'VOIDED') return 'danger'
  return 'info'
}

async function load() {
  loading.value = true
  try {
    const page = await listRedeemCodes({
      plan: query.plan || undefined,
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
  query.plan = ''
  query.status = ''
  query.page = 0
  load()
}

function handlePageChange(p: number) {
  query.page = p - 1
  load()
}

function openGenerate() {
  genForm.plan = 'PRO'
  genForm.durationDays = 30
  genForm.count = 10
  generatedCodes.value = []
  genVisible.value = true
}

async function submitGenerate() {
  if (genForm.count < 1 || genForm.count > 500) {
    ElMessage.warning('单次生成数量 1-500')
    return
  }
  if (genForm.durationDays < 1 || genForm.durationDays > 3650) {
    ElMessage.warning('有效天数 1-3650')
    return
  }
  genLoading.value = true
  try {
    const codes = await generateRedeemCodes({
      plan: genForm.plan,
      durationDays: genForm.durationDays,
      count: genForm.count,
    })
    generatedCodes.value = codes.map((c) => c.code)
    ElMessage.success(`已生成 ${codes.length} 张卡密`)
    await load()
  } catch (e) {
    ElMessage.error(`生成失败: ${(e as Error).message}`)
  } finally {
    genLoading.value = false
  }
}

function copyAllCodes() {
  if (generatedCodes.value.length === 0) return
  const text = generatedCodes.value.join('\n')
  navigator.clipboard
    .writeText(text)
    .then(() => ElMessage.success('已复制到剪贴板'))
    .catch(() => ElMessage.error('复制失败, 请手动选择'))
}

async function handleVoid(row: RedeemCode) {
  if (row.status === 'USED') {
    ElMessage.warning('已使用的卡密不可作废')
    return
  }
  try {
    await ElMessageBox.confirm(`确定作废卡密 ${row.code}?`, '提示', { type: 'warning' })
  } catch {
    return
  }
  try {
    await voidRedeemCode(row.id)
    ElMessage.success('已作废')
    await load()
  } catch (e) {
    ElMessage.error(`作废失败: ${(e as Error).message}`)
  }
}

onMounted(load)
</script>

<template>
  <el-card>
    <template #header>
      <div class="card-header">
        <span>卡密管理</span>
        <div>
          <el-button type="primary" :icon="Plus" @click="openGenerate">生成卡密</el-button>
          <el-button :icon="Refresh" :loading="loading" @click="load">刷新</el-button>
        </div>
      </div>
    </template>

    <el-form :inline="true" :model="query" class="filter-form">
      <el-form-item label="套餐">
        <el-select v-model="query.plan" placeholder="全部" clearable style="width: 120px">
          <el-option label="PRO" value="PRO" />
          <el-option label="TEAM" value="TEAM" />
        </el-select>
      </el-form-item>
      <el-form-item label="状态">
        <el-select v-model="query.status" placeholder="全部" clearable style="width: 120px">
          <el-option label="未使用" value="UNUSED" />
          <el-option label="已使用" value="USED" />
          <el-option label="已过期" value="EXPIRED" />
          <el-option label="已作废" value="VOIDED" />
        </el-select>
      </el-form-item>
      <el-form-item>
        <el-button type="primary" :icon="Search" @click="handleSearch">查询</el-button>
        <el-button @click="handleReset">重置</el-button>
      </el-form-item>
    </el-form>

    <el-table v-loading="loading" :data="list" stripe border>
      <el-table-column prop="id" label="ID" width="80" />
      <el-table-column prop="code" label="卡密" min-width="240">
        <template #default="{ row }">
          <code style="font-size: 12px; user-select: all">{{ row.code }}</code>
        </template>
      </el-table-column>
      <el-table-column prop="plan" label="套餐" width="100">
        <template #default="{ row }">
          <el-tag :type="row.plan === 'TEAM' ? 'danger' : 'warning'" effect="dark">
            {{ row.plan }}
          </el-tag>
        </template>
      </el-table-column>
      <el-table-column prop="durationDays" label="有效天数" width="100" />
      <el-table-column prop="status" label="状态" width="100">
        <template #default="{ row }">
          <el-tag :type="statusType(row.status)" effect="plain">{{ row.status }}</el-tag>
        </template>
      </el-table-column>
      <el-table-column prop="usedBy" label="使用者" width="100">
        <template #default="{ row }">
          <span v-if="row.usedBy">UID {{ row.usedBy }}</span>
          <span v-else class="muted">-</span>
        </template>
      </el-table-column>
      <el-table-column prop="usedAt" label="使用时间" width="170">
        <template #default="{ row }">
          <span v-if="row.usedAt">{{ row.usedAt }}</span>
          <span v-else class="muted">-</span>
        </template>
      </el-table-column>
      <el-table-column prop="createdAt" label="创建时间" width="170" />
      <el-table-column label="操作" width="120" fixed="right">
        <template #default="{ row }">
          <el-button
            v-if="row.status === 'UNUSED'"
            text
            type="danger"
            :icon="Close"
            @click="handleVoid(row as RedeemCode)"
          >
            作废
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

  <!-- 生成对话框 -->
  <el-dialog v-model="genVisible" title="生成卡密" width="540px">
    <el-form :model="genForm" label-width="100px">
      <el-form-item label="套餐">
        <el-radio-group v-model="genForm.plan">
          <el-radio-button value="PRO">PRO (¥19/月)</el-radio-button>
          <el-radio-button value="TEAM">TEAM (¥99/月)</el-radio-button>
        </el-radio-group>
      </el-form-item>
      <el-form-item label="有效天数">
        <el-input-number v-model="genForm.durationDays" :min="1" :max="3650" />
      </el-form-item>
      <el-form-item label="生成数量">
        <el-input-number v-model="genForm.count" :min="1" :max="500" />
        <span class="muted" style="margin-left: 8px">单次 1-500</span>
      </el-form-item>
    </el-form>

    <div v-if="generatedCodes.length > 0" class="result-box">
      <div class="result-header">
        <span>已生成 {{ generatedCodes.length }} 张卡密</span>
        <el-button text type="primary" :icon="CopyDocument" @click="copyAllCodes">
          一键复制
        </el-button>
      </div>
      <pre class="code-list">{{ generatedCodes.join('\n') }}</pre>
    </div>

    <template #footer>
      <el-button @click="genVisible = false">关闭</el-button>
      <el-button
        v-if="generatedCodes.length === 0"
        type="primary"
        :loading="genLoading"
        @click="submitGenerate"
      >生成</el-button>
    </template>
  </el-dialog>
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
.result-box {
  margin-top: 12px;
  background: #fafafa;
  border-radius: 8px;
  padding: 12px;
}
.result-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 8px;
  font-weight: 600;
}
.code-list {
  font-size: 12px;
  background: #fff;
  padding: 8px;
  border-radius: 4px;
  max-height: 200px;
  overflow: auto;
  margin: 0;
  white-space: pre-wrap;
  word-break: break-all;
}
</style>
