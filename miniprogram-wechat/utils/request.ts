/**
 * 微信小程序网络请求封装（按 ADR 0002 统一返回壳 + ADR 0005 JWT 鉴权）
 */
import type { ApiEnvelope } from './types'
import { auth } from './auth'

const app = getApp<IAppOption>()

export interface RequestOptions {
  url: string
  method?: 'GET' | 'POST' | 'PUT' | 'DELETE'
  data?: unknown
  header?: Record<string, string>
  /** 跳过 401 跳登录（用于登录接口本身） */
  skipAuthRedirect?: boolean
}

/**
 * 业务请求。自动剥壳、自动注入 Bearer Token、401 自动跳登录。
 */
export function request<T>(options: RequestOptions): Promise<T> {
  const fullUrl = app.globalData.backendBaseUrl + options.url
  const token = auth.getAccessToken()

  return new Promise((resolve, reject) => {
    wx.request({
      url: fullUrl,
      method: options.method ?? 'GET',
      data: options.data,
      header: {
        'Content-Type': 'application/json',
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
        ...options.header,
      },
      success: (res) => {
        // 401: token 失效或无权限
        if (res.statusCode === 401) {
          if (!options.skipAuthRedirect) {
            auth.clear()
            auth.redirectToLogin()
          }
          reject(new Error('未登录或登录已过期'))
          return
        }
        if (res.statusCode !== 200) {
          reject(new Error(`HTTP ${res.statusCode}`))
          return
        }
        const body = res.data as ApiEnvelope<T>
        if (body.code !== 0) {
          reject(new Error(body.message || `业务错误: code=${body.code}`))
          return
        }
        resolve(body.data)
      },
      fail: (err) => reject(new Error(err.errMsg ?? '网络错误')),
    })
  })
}
