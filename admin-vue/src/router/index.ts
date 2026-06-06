/**
 * 路由 + 鉴权守卫 (按 ADR 0005 §1)
 * - 路由 meta.requiresAuth = true: 必须登录
 * - 路由 meta.requiresAdmin = true: 必须 ADMIN 角色
 * - 未登录跳 /login?redirect=<原路径>
 * - 已登录访问 /login 直接跳首页
 */
import { createRouter, createWebHistory, type RouteRecordRaw } from 'vue-router'
import { useAuthStore } from '@/stores/auth'

const routes: RouteRecordRaw[] = [
  {
    path: '/login',
    name: 'login',
    component: () => import('@/views/Login.vue'),
    meta: { title: '登录', public: true },
  },
  {
    path: '/',
    component: () => import('@/layouts/MainLayout.vue'),
    meta: { requiresAuth: true, requiresAdmin: true },
    children: [
      {
        path: '',
        name: 'dashboard',
        component: () => import('@/views/Dashboard.vue'),
        meta: { title: '仪表盘', requiresAuth: true, requiresAdmin: true },
      },
      {
        path: 'users',
        name: 'users',
        component: () => import('@/views/Users.vue'),
        meta: { title: '用户管理', requiresAuth: true, requiresAdmin: true },
      },
      {
        path: 'users/:id',
        name: 'user-detail',
        component: () => import('@/views/UserDetail.vue'),
        meta: { title: '用户详情', requiresAuth: true, requiresAdmin: true },
        props: true,
      },
      {
        path: 'orders',
        name: 'orders',
        component: () => import('@/views/Orders.vue'),
        meta: { title: '订单监控', requiresAuth: true, requiresAdmin: true },
      },
      {
        path: 'orders/:id',
        name: 'order-detail',
        component: () => import('@/views/OrderDetail.vue'),
        meta: { title: '订单详情', requiresAuth: true, requiresAdmin: true },
        props: true,
      },
      {
        path: 'schedules',
        name: 'schedules',
        component: () => import('@/views/Schedules.vue'),
        meta: { title: '调度看板', requiresAuth: true, requiresAdmin: true },
      },
      {
        path: 'pool',
        name: 'pool',
        component: () => import('@/views/Pool.vue'),
        meta: { title: '模拟器池', requiresAuth: true, requiresAdmin: true },
      },
      {
        path: 'billing',
        name: 'billing',
        component: () => import('@/views/Billing.vue'),
        meta: { title: '订阅管理', requiresAuth: true, requiresAdmin: true },
      },
      {
        path: 'redeem-codes',
        name: 'redeem-codes',
        component: () => import('@/views/RedeemCodes.vue'),
        meta: { title: '卡密管理', requiresAuth: true, requiresAdmin: true },
      },
      {
        path: 'risk',
        name: 'risk',
        component: () => import('@/views/Risk.vue'),
        meta: { title: '风控看板', requiresAuth: true, requiresAdmin: true },
      },
      {
        path: 'audit',
        name: 'audit',
        component: () => import('@/views/AuditLog.vue'),
        meta: { title: '审计日志', requiresAuth: true, requiresAdmin: true },
      },
      {
        path: 'metrics',
        name: 'metrics',
        component: () => import('@/views/Metrics.vue'),
        meta: { title: '监控指标', requiresAuth: true, requiresAdmin: true },
      },
      {
        path: 'about',
        name: 'about',
        component: () => import('@/views/About.vue'),
        meta: { title: '关于', requiresAuth: true, requiresAdmin: true },
      },
    ],
  },
  {
    path: '/:pathMatch(.*)*',
    name: 'not-found',
    component: () => import('@/views/Login.vue'),
    meta: { title: '404', public: true },
  },
]

const router = createRouter({
  history: createWebHistory(),
  routes,
})

router.beforeEach((to) => {
  const auth = useAuthStore()
  const requiresAuth = to.matched.some((r) => r.meta.requiresAuth)
  const requiresAdmin = to.matched.some((r) => r.meta.requiresAdmin)

  // 已登录访问 /login -> 跳首页
  if (to.path === '/login' && auth.isLoggedIn && auth.isAdmin) {
    return { path: '/' }
  }

  if (requiresAuth && !auth.isLoggedIn) {
    return { path: '/login', query: { redirect: to.fullPath } }
  }

  if (requiresAdmin && !auth.isAdmin) {
    return { path: '/login', query: { redirect: to.fullPath } }
  }

  return true
})

router.afterEach((to) => {
  if (to.meta.title) {
    document.title = `${to.meta.title} - Meal-Agent`
  }
})

export default router
