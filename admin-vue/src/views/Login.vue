<script setup lang="ts">
/**
 * 管理员登录页 (按 ADR 0005 §1 + ADR 0002 §4)
 * 账号密码 → JWT, 角色 ADMIN 才能进
 * 后端需提供 POST /api/v1/auth/admin-login
 */
import { reactive, ref } from 'vue'
import { useRouter, useRoute } from 'vue-router'
import { ElMessage } from 'element-plus'
import { User, Lock } from '@element-plus/icons-vue'
import { adminLogin } from '@/api/auth'
import { useAuthStore } from '@/stores/auth'

defineOptions({ name: 'Login' })

const router = useRouter()
const route = useRoute()
const auth = useAuthStore()

const form = reactive({ username: '', password: '' })
const loading = ref(false)
const errorMsg = ref('')

async function handleSubmit() {
  if (!form.username || !form.password) {
    errorMsg.value = '请输入账号和密码'
    return
  }
  loading.value = true
  errorMsg.value = ''
  try {
    const resp = await adminLogin(form.username, form.password)
    auth.setAuth({
      accessToken: resp.accessToken,
      refreshToken: resp.refreshToken,
      userId: resp.userId,
      role: resp.role,
      accessExpiresAt: resp.accessExpiresAt,
    })
    if (resp.role !== 'ADMIN') {
      ElMessage.warning('当前账号非管理员, 无权进入后台')
      auth.clear()
      return
    }
    ElMessage.success('登录成功')
    const redirect = (route.query.redirect as string) || '/'
    router.replace(redirect)
  } catch (err) {
    errorMsg.value = (err as Error).message || '登录失败'
  } finally {
    loading.value = false
  }
}
</script>

<template>
  <div class="login-page">
    <el-card class="login-card">
      <template #header>
        <div class="card-title">🍱 Meal-Agent 管理后台登录</div>
      </template>
      <el-form :model="form" label-position="top" @submit.prevent="handleSubmit">
        <el-form-item label="账号">
          <el-input
            v-model="form.username"
            :prefix-icon="User"
            placeholder="管理员账号"
            autocomplete="username"
          />
        </el-form-item>
        <el-form-item label="密码">
          <el-input
            v-model="form.password"
            :prefix-icon="Lock"
            type="password"
            placeholder="密码"
            show-password
            autocomplete="current-password"
            @keyup.enter="handleSubmit"
          />
        </el-form-item>
        <el-alert
          v-if="errorMsg"
          :title="errorMsg"
          type="error"
          :closable="false"
          show-icon
          style="margin-bottom: 12px"
        />
        <el-button
          type="primary"
          :loading="loading"
          style="width: 100%"
          @click="handleSubmit"
        >
          登录
        </el-button>
      </el-form>
      <div class="tip">
        后端需提供 <code>POST /api/v1/auth/admin-login</code> 端点
      </div>
    </el-card>
  </div>
</template>

<style scoped>
.login-page {
  height: 100vh;
  display: flex;
  align-items: center;
  justify-content: center;
  background: linear-gradient(135deg, #001529 0%, #1f3a5f 100%);
}
.login-card {
  width: 400px;
}
.card-title {
  font-size: 18px;
  font-weight: 600;
  text-align: center;
}
.tip {
  margin-top: 12px;
  font-size: 12px;
  color: #909399;
  text-align: center;
}
code {
  background: #f5f7fa;
  padding: 1px 4px;
  border-radius: 3px;
  font-size: 11px;
}
</style>
