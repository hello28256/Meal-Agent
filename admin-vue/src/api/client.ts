/**
 * Axios 实例 + JWT 注入 + 401 自动刷新（按 ADR 0002 §2 + ADR 0005 §1）
 * - 请求拦截: 注入 Authorization: Bearer <access>
 * - 响应拦截: 401 触发 refresh, 旋转成功后重放原请求
 * - 统一返回壳解包: 业务拿到的 response.data 已经是后端 data 字段
 */
import axios, { AxiosError, type AxiosRequestConfig, type AxiosResponse } from 'axios'
import { ElMessage } from 'element-plus'
import { useAuthStore } from '@/stores/auth'
import { refresh as apiRefresh } from './auth'

// 后端统一返回壳 (按 ADR 0002 §1)
export interface ApiEnvelope<T> {
  code: number
  message: string
  data: T
}

const client = axios.create({
  baseURL: import.meta.env.VITE_BACKEND_JAVA_URL,
  timeout: 15000,
})

// ----------- 防止 401 循环刷新的内存锁 -----------
let isRefreshing = false
let pendingQueue: Array<(token: string) => void> = []

function processQueue(token: string) {
  pendingQueue.forEach((cb) => cb(token))
  pendingQueue = []
}

function failQueue(err: unknown) {
  pendingQueue.forEach((cb) => cb(''))
  pendingQueue = []
}

// ----------- 请求拦截: 注入 JWT -----------
client.interceptors.request.use((config) => {
  const auth = useAuthStore()
  if (auth.accessToken) {
    config.headers = config.headers ?? {}
    config.headers['Authorization'] = `Bearer ${auth.accessToken}`
  }
  return config
})

// ----------- 响应拦截: 解包 + 401 刷新 -----------
client.interceptors.response.use(
  (response: AxiosResponse<ApiEnvelope<unknown>>) => {
    const body = response.data
    if (!body || typeof body !== 'object' || !('code' in body)) {
      // 非标准响应 (例如 SSE / 文件下载), 原样返回
      return response
    }
    if (body.code !== 0) {
      return Promise.reject(new Error(body.message || `业务错误: code=${body.code}`))
    }
    // 把 data 提到外层, 调用方直接用 response.data
    return { ...response, data: body.data } as AxiosResponse
  },
  async (error: AxiosError) => {
    const original = error.config as AxiosRequestConfig & { _retry?: boolean }
    const auth = useAuthStore()

    // 没有原始配置 / 不需要刷新的路径 -> 直接抛
    if (!original || original._retry) {
      return Promise.reject(error)
    }
    // 已经是 refresh 请求失败 -> 清登录态
    if (original.url?.includes('/api/v1/auth/refresh')) {
      auth.clear()
      return Promise.reject(error)
    }

    const status = error.response?.status
    if (status === 401 && auth.refreshToken) {
      // 队列化: 同一时刻只允许一个 refresh 请求
      if (isRefreshing) {
        return new Promise<AxiosResponse>((resolve) => {
          pendingQueue.push((newToken) => {
            if (!newToken) {
              resolve(Promise.reject(error) as unknown as AxiosResponse)
              return
            }
            original.headers = original.headers ?? {}
            original.headers['Authorization'] = `Bearer ${newToken}`
            original._retry = true
            resolve(client(original))
          })
        })
      }

      original._retry = true
      isRefreshing = true
      try {
        const resp = await apiRefresh(auth.refreshToken)
        auth.setAuth({
          accessToken: resp.accessToken,
          refreshToken: resp.refreshToken,
          userId: resp.userId,
          role: resp.role,
          accessExpiresAt: resp.accessExpiresAt,
        })
        processQueue(resp.accessToken)
        original.headers = original.headers ?? {}
        original.headers['Authorization'] = `Bearer ${resp.accessToken}`
        return client(original)
      } catch (refreshErr) {
        failQueue(refreshErr)
        auth.clear()
        ElMessage.error('登录已过期, 请重新登录')
        // 用 location 强制跳, 避免组件销毁期间 router 报错
        window.location.href = '/login'
        return Promise.reject(refreshErr)
      } finally {
        isRefreshing = false
      }
    }

    // 其它错误: 业务层已经统一解包过, 这里再补一刀 (例如网络错误)
    const msg =
      (error.response?.data as { message?: string } | undefined)?.message ??
      error.message ??
      '网络错误'
    return Promise.reject(new Error(msg))
  },
)

export default client
