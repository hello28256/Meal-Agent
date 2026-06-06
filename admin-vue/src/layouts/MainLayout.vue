<script setup lang="ts">
/**
 * 主布局 - 侧边栏 + 顶栏 + 内容区
 * 侧边栏: Dashboard / 用户管理 / 订单监控 / 调度看板 / 模拟器池 / 关于
 * 顶栏: 当前管理员 + 登出
 */
import { computed, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  House,
  User,
  Tickets,
  AlarmClock,
  Cellphone,
  Document,
  SwitchButton,
  Refresh,
  Expand,
  Fold,
  Wallet,
  Key,
  Warning,
  List,
  DataLine,
} from '@element-plus/icons-vue'
import { useAuthStore } from '@/stores/auth'
import { logout as apiLogout } from '@/api/auth'

defineOptions({ name: 'MainLayout' })

const router = useRouter()
const auth = useAuthStore()
const collapsed = ref(false)

const title = computed(() => import.meta.env.VITE_APP_TITLE ?? 'Meal-Agent 管理后台')

const menus = [
  { path: '/', name: '仪表盘', icon: House },
  { path: '/users', name: '用户管理', icon: User },
  { path: '/orders', name: '订单监控', icon: Tickets },
  { path: '/schedules', name: '调度看板', icon: AlarmClock },
  { path: '/pool', name: '模拟器池', icon: Cellphone },
  { path: '/billing', name: '订阅管理', icon: Wallet },
  { path: '/redeem-codes', name: '卡密管理', icon: Key },
  { path: '/risk', name: '风控看板', icon: Warning },
  { path: '/audit', name: '审计日志', icon: List },
  { path: '/metrics', name: '监控指标', icon: DataLine },
  { path: '/about', name: '关于', icon: Document },
]

async function handleLogout() {
  try {
    await ElMessageBox.confirm('确定登出?', '提示', { type: 'warning' })
  } catch {
    return
  }
  try {
    await apiLogout()
  } catch {
    /* 后端失败也清前端态 */
  }
  auth.clear()
  ElMessage.success('已登出')
  router.replace('/login')
}

function refreshPage() {
  router.go(0)
}
</script>

<template>
  <el-container class="layout">
    <el-aside :width="collapsed ? '64px' : '220px'" class="aside">
      <div class="logo">
        <span v-if="!collapsed">🍱 {{ title }}</span>
        <span v-else>🍱</span>
      </div>
      <el-menu
        :default-active="router.currentRoute.value.path"
        :collapse="collapsed"
        background-color="#001529"
        text-color="rgba(255,255,255,0.85)"
        active-text-color="#409eff"
        router
      >
        <el-menu-item v-for="m in menus" :key="m.path" :index="m.path">
          <el-icon><component :is="m.icon" /></el-icon>
          <template #title>{{ m.name }}</template>
        </el-menu-item>
      </el-menu>
    </el-aside>

    <el-container>
      <el-header class="header">
        <div class="header-left">
          <el-button text :icon="collapsed ? Expand : Fold" @click="collapsed = !collapsed" />
          <el-breadcrumb separator="/">
            <el-breadcrumb-item :to="{ path: '/' }">首页</el-breadcrumb-item>
            <el-breadcrumb-item>
              {{ router.currentRoute.value.meta.title ?? '' }}
            </el-breadcrumb-item>
          </el-breadcrumb>
        </div>
        <div class="header-right">
          <el-tag v-if="auth.role" :type="auth.role === 'ADMIN' ? 'danger' : 'info'" effect="dark">
            {{ auth.role }}
          </el-tag>
          <span class="user-name">UID {{ auth.userId }}</span>
          <el-button text :icon="Refresh" @click="refreshPage">刷新</el-button>
          <el-button text :icon="SwitchButton" @click="handleLogout">登出</el-button>
        </div>
      </el-header>

      <el-main class="main">
        <RouterView />
      </el-main>
    </el-container>
  </el-container>
</template>

<style scoped>
.layout {
  height: 100vh;
}
.aside {
  background: #001529;
  color: #fff;
  transition: width 0.2s;
  overflow-x: hidden;
}
.logo {
  height: 60px;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 16px;
  font-weight: 600;
  color: #fff;
  border-bottom: 1px solid #1f2d3d;
  white-space: nowrap;
}
:deep(.el-menu) {
  border-right: none;
}
.header {
  background: #fff;
  border-bottom: 1px solid #e6e6e6;
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 0 16px;
}
.header-left {
  display: flex;
  align-items: center;
  gap: 16px;
}
.header-right {
  display: flex;
  align-items: center;
  gap: 12px;
}
.user-name {
  font-size: 13px;
  color: #606266;
}
.main {
  background: #f0f2f5;
  padding: 16px;
  overflow: auto;
}
</style>
