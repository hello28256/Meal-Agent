/**
 * 鉴权 API（按 ADR 0002 §4 + ADR 0005 §1）
 * - 管理员账号密码登录 → 双 token
 * - refresh: 旋转 refresh token, 旧 jti 进黑名单
 * - logout: 撤销当前 refresh token
 */
import client, { type ApiEnvelope } from './client'

export interface LoginResponse {
  userId: number
  role: string
  clientType: string
  accessToken: string
  refreshToken: string
  accessExpiresAt: number
  refreshExpiresAt: number
}

export async function adminLogin(username: string, password: string): Promise<LoginResponse> {
  // 后端需提供 POST /api/v1/auth/admin-login (账号密码登录)
  // 契约: { username, password } -> LoginResponse
  const resp = await client.post<ApiEnvelope<LoginResponse>>('/api/v1/auth/admin-login', {
    username,
    password,
  })
  return resp.data.data
}

export async function logout(): Promise<void> {
  await client.post<ApiEnvelope<null>>('/api/v1/auth/logout')
}

export async function refresh(oldRefresh: string): Promise<LoginResponse> {
  // refresh 走专用 header (不带 access), 防止 access 失效时的循环
  const resp = await client.post<ApiEnvelope<LoginResponse>>(
    '/api/v1/auth/refresh',
    {},
    { headers: { Authorization: `Bearer ${oldRefresh}` } },
  )
  return resp.data.data
}
