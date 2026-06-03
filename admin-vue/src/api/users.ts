/**
 * 用户管理 API（按 ADR 0005 §1 + §4）
 * - 列表: 管理员视角, 分页 + 关键字 + 状态筛选
 * - 详情: 单一用户完整信息 (含偏好 / 美团账号状态)
 * - 封禁/解封: 状态机 ACTIVE <-> BANNED
 * <p>
 * 多租户: 列表自动按 JWT 角色过滤 — ADMIN 看全量, USER 仅看自己 (由后端保证)
 */
import client, { type ApiEnvelope } from './client'

export interface UserSummary {
  id: number
  unionid?: string | null
  nickname?: string | null
  avatarUrl?: string | null
  role: string
  status: string
  createdAt: string
}

export interface PageResp<T> {
  content: T[]
  totalElements: number
  totalPages: number
  number: number
  size: number
}

export interface UserPreference {
  budgetMax?: number | null
  tasteTags?: string[]
  avoidMerchants?: string[]
  deliveryAddr?: string | null
}

export interface MeituanAccountStatus {
  status: string // ACTIVE / EXPIRED / INVALID
  expiresAt?: string | null
  lastLoginAt?: string | null
}

export interface UserDetail extends UserSummary {
  miniappOpenid?: string | null
  preference?: UserPreference | null
  meituanAccount?: MeituanAccountStatus | null
}

export interface ListUsersParams {
  keyword?: string
  status?: string
  role?: string
  page?: number
  size?: number
}

export async function listUsers(params: ListUsersParams): Promise<PageResp<UserSummary>> {
  // 后端需提供 GET /api/v1/admin/users (ADMIN 角色) — 当前后端仅有 /api/v1/users/me
  // 这里用 query string 传参, 关键字 + 状态 + 分页
  const resp = await client.get<ApiEnvelope<PageResp<UserSummary>>>('/api/v1/admin/users', {
    params,
  })
  return resp.data.data
}

export async function getUser(id: number): Promise<UserDetail> {
  const resp = await client.get<ApiEnvelope<UserDetail>>(`/api/v1/admin/users/${id}`)
  return resp.data.data
}

export async function banUser(id: number, reason?: string): Promise<void> {
  await client.post<ApiEnvelope<null>>(`/api/v1/admin/users/${id}/ban`, { reason })
}

export async function unbanUser(id: number): Promise<void> {
  await client.post<ApiEnvelope<null>>(`/api/v1/admin/users/${id}/unban`)
}
