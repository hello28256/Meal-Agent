<script setup lang="ts">
/**
 * 用户列表 (按 ADR 0005 §1)
 * 搜索/筛选/封禁/解封; 跳转到用户详情
 */
import { onMounted, reactive, ref, computed } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Search, Refresh, View } from '@element-plus/icons-vue'
import { listUsers, banUser, unbanUser, type UserSummary } from '@/api/users'

defineOptions({ name: 'Users' })

const router = useRouter()

const loading = ref(false)
const list = ref<UserSummary[]>([])
const total = ref(0)

const query = reactive({
  keyword: '',
  status: '' as '' | 'ACTIVE' | 'BANNED',
  role: '' as '' | 'USER' | 'ADMIN' | 'JOB',
  page: 0,
  size: 20,
})

const statusTagType = computed(() => (s: string) => {
  if (s === 'ACTIVE') return 'success'
  if (s === 'BANNED') return 'danger'
  return 'info'
})

async function load() {
  loading.value = true
  try {
    const page = await listUsers({
      keyword: query.keyword || undefined,
      status: query.status || undefined,
      role: query.role || undefined,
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
  query.keyword = ''
  query.status = ''
  query.role = ''
  query.page = 0
  load()
}

function handlePageChange(p: number) {
  query.page = p - 1
  load()
}

function gotoDetail(row: UserSummary) {
  router.push({ name: 'user-detail', params: { id: row.id } })
}

async function handleBan(row: UserSummary) {
  try {
    const { value: reason } = await ElMessageBox.prompt('请输入封禁原因', '封禁用户', {
      inputPattern: /\S+/,
      inputErrorMessage: '原因不能为空',
    })
    await banUser(row.id, reason)
    ElMessage.success(`用户 #${row.id} 已封禁`)
    await load()
  } catch (e) {
    if (e === 'cancel') return
    ElMessage.error(`封禁失败: ${(e as Error).message}`)
  }
}

async function handleUnban(row: UserSummary) {
  try {
    await ElMessageBox.confirm(`确定解封用户 #${row.id}?`, '提示', { type: 'warning' })
  } catch {
    return
  }
  try {
    await unbanUser(row.id)
    ElMessage.success(`用户 #${row.id} 已解封`)
    await load()
  } catch (e) {
    ElMessage.error(`解封失败: ${(e as Error).message}`)
  }
}

onMounted(load)
</script>

<template>
  <el-card>
    <template #header>
      <div class="card-header">
        <span>用户列表</span>
        <el-button :icon="Refresh" :loading="loading" @click="load">刷新</el-button>
      </div>
    </template>

    <el-form :inline="true" :model="query" class="filter-form">
      <el-form-item label="关键字">
        <el-input
          v-model="query.keyword"
          placeholder="昵称 / unionid / openid"
          clearable
          style="width: 220px"
          @keyup.enter="handleSearch"
        />
      </el-form-item>
      <el-form-item label="状态">
        <el-select v-model="query.status" placeholder="全部" clearable style="width: 120px">
          <el-option label="正常" value="ACTIVE" />
          <el-option label="封禁" value="BANNED" />
        </el-select>
      </el-form-item>
      <el-form-item label="角色">
        <el-select v-model="query.role" placeholder="全部" clearable style="width: 120px">
          <el-option label="普通用户" value="USER" />
          <el-option label="管理员" value="ADMIN" />
          <el-option label="服务账号" value="JOB" />
        </el-select>
      </el-form-item>
      <el-form-item>
        <el-button type="primary" :icon="Search" @click="handleSearch">查询</el-button>
        <el-button @click="handleReset">重置</el-button>
      </el-form-item>
    </el-form>

    <el-table v-loading="loading" :data="list" stripe border>
      <el-table-column prop="id" label="ID" width="80" />
      <el-table-column label="头像" width="70">
        <template #default="{ row }">
          <el-avatar :src="row.avatarUrl" :size="32">
            {{ row.nickname?.charAt(0) ?? 'U' }}
          </el-avatar>
        </template>
      </el-table-column>
      <el-table-column prop="nickname" label="昵称" min-width="120" show-overflow-tooltip />
      <el-table-column prop="unionid" label="unionid" min-width="180" show-overflow-tooltip />
      <el-table-column prop="role" label="角色" width="100">
        <template #default="{ row }">
          <el-tag :type="row.role === 'ADMIN' ? 'danger' : 'info'" effect="plain">
            {{ row.role }}
          </el-tag>
        </template>
      </el-table-column>
      <el-table-column prop="status" label="状态" width="100">
        <template #default="{ row }">
          <el-tag :type="statusTagType(row.status)" effect="dark">{{ row.status }}</el-tag>
        </template>
      </el-table-column>
      <el-table-column prop="createdAt" label="注册时间" width="180" />
      <el-table-column label="操作" width="240" fixed="right">
        <template #default="{ row }">
          <el-button text type="primary" :icon="View" @click="gotoDetail(row)">详情</el-button>
          <el-button
            v-if="row.status === 'ACTIVE'"
            text
            type="danger"
            @click="handleBan(row)"
          >
            封禁
          </el-button>
          <el-button v-else text type="success" @click="handleUnban(row)">解封</el-button>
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
</style>
