/**
 * 管理员鉴权状态（按 ADR 0005 §1 + ADR 0002 §2）
 * - 双 token: accessToken (2h) + refreshToken (30d)
 * - 持久化到 localStorage, 跨标签页共享
 * - 角色 ADMIN 才能进后台 (非 ADMIN 会被路由守卫踢到 /login)
 */
import { defineStore } from 'pinia'
import { computed, ref } from 'vue'

const STORAGE_KEY = 'meal-agent-admin-auth'

export interface AuthSnapshot {
  accessToken: string
  refreshToken: string
  userId: number
  role: string
  accessExpiresAt: number
}

function loadFromStorage(): AuthSnapshot | null {
  const raw = localStorage.getItem(STORAGE_KEY)
  if (!raw) return null
  try {
    return JSON.parse(raw) as AuthSnapshot
  } catch {
    return null
  }
}

function saveToStorage(snap: AuthSnapshot | null) {
  if (snap) {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(snap))
  } else {
    localStorage.removeItem(STORAGE_KEY)
  }
}

export const useAuthStore = defineStore('auth', () => {
  const initial = loadFromStorage()
  const accessToken = ref<string>(initial?.accessToken ?? '')
  const refreshToken = ref<string>(initial?.refreshToken ?? '')
  const userId = ref<number>(initial?.userId ?? 0)
  const role = ref<string>(initial?.role ?? '')
  const accessExpiresAt = ref<number>(initial?.accessExpiresAt ?? 0)

  const isLoggedIn = computed(() => !!accessToken.value && role.value !== '')
  const isAdmin = computed(() => role.value === 'ADMIN')

  function setAuth(snap: AuthSnapshot) {
    accessToken.value = snap.accessToken
    refreshToken.value = snap.refreshToken
    userId.value = snap.userId
    role.value = snap.role
    accessExpiresAt.value = snap.accessExpiresAt
    saveToStorage(snap)
  }

  function clear() {
    accessToken.value = ''
    refreshToken.value = ''
    userId.value = 0
    role.value = ''
    accessExpiresAt.value = 0
    saveToStorage(null)
  }

  return {
    accessToken,
    refreshToken,
    userId,
    role,
    accessExpiresAt,
    isLoggedIn,
    isAdmin,
    setAuth,
    clear,
  }
})
