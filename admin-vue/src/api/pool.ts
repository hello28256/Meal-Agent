/**
 * 模拟器池 API (Python FastAPI 端, 见 agent-python/src/meal_agent/pool/routes.py)
 * - 列表: 全部槽位, 可按 state 过滤
 * - 详情: 单槽位
 * - 统计: 池分布, 看板用
 * <p>
 * 红线 3: 池在 K8s 内部网络, 假定 Java 已做用户校验转发; 前端只读
 */
import axios, { type AxiosResponse } from 'axios'

// 池响应不走 Java 的 ApiResponse 壳, 直接是 FastAPI 默认 JSON
export interface PoolSlot {
  slot_id: string
  adb_serial: string
  state: string // WARM / ASSIGNED / BUSY / DRAINING / DEAD
  user_id: string
  last_heartbeat: number
  last_active: number
  created_at: number
  task_id: string
  notes: string
}

export interface PoolStats {
  total: number
  by_state: Record<string, number>
}

// 池 API 走单独的 axios 实例, baseURL 直指 Python Agent (不经 Java 转发)
const poolClient = axios.create({
  baseURL: import.meta.env.VITE_BACKEND_AGENT_URL,
  timeout: 8000,
})

// 复用主 client 的 JWT 注入 (从 auth store 读)
poolClient.interceptors.request.use((config) => {
  const raw = localStorage.getItem('meal-agent-admin-auth')
  if (raw) {
    try {
      const snap = JSON.parse(raw) as { accessToken?: string }
      if (snap.accessToken) {
        config.headers = config.headers ?? {}
        config.headers['Authorization'] = `Bearer ${snap.accessToken}`
      }
    } catch {
      /* ignore */
    }
  }
  return config
})

export async function listPoolSlots(state?: string): Promise<PoolSlot[]> {
  const resp: AxiosResponse<PoolSlot[]> = await poolClient.get('/api/v1/pool/slots', {
    params: state ? { state } : undefined,
  })
  return resp.data
}

export async function getPoolStats(): Promise<PoolStats> {
  const resp: AxiosResponse<PoolStats> = await poolClient.get('/api/v1/pool/stats')
  return resp.data
}
