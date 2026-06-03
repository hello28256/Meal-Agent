/**
 * 风控 API (按 ADR 0006 §4 美团风控)
 * - 账号健康度: 拉异常用户列表 (HEALTHY/RISKY/CRITICAL)
 * - 降级: 管理员可手动重置冷却
 * - 审计: 谁在什么时候访问了哪个 user_id
 * <p>
 * 数据源: Java backend (account_health + audit_log 表)
 */
import client, { type ApiEnvelope } from './client'
import type { PageResp } from './users'

export type Health = 'HEALTHY' | 'RISKY' | 'CRITICAL'

export interface AccountHealth {
  userId: number
  userNickname?: string
  health: Health
  anomaly7d: number
  captcha7d: number
  loginFail7d: number
  cartSuccess7d: number
  cooldownUntil: string | null
  updatedAt: string
}

export interface ListHealthParams {
  health?: Health
  page?: number
  size?: number
}

export interface AuditLog {
  id: number
  actorId: number
  actorNickname?: string
  action: string // VIEW_COOKIE / UPDATE_PREF / DELETE_USER / CHANGE_PLAN / etc
  targetUserId: number | null
  ip?: string
  userAgent?: string
  createdAt: string
}

export interface ListAuditParams {
  actorId?: number
  targetUserId?: number
  action?: string
  page?: number
  size?: number
}

// ---------- 健康度 ----------

export async function listAccountHealth(
  params: ListHealthParams,
): Promise<PageResp<AccountHealth>> {
  const resp = await client.get<ApiEnvelope<PageResp<AccountHealth>>>(
    '/api/v1/admin/risk/account-health',
    { params },
  )
  return resp.data.data
}

export async function resetCooldown(userId: number): Promise<void> {
  await client.post<ApiEnvelope<null>>(
    `/api/v1/admin/risk/users/${userId}/reset-cooldown`,
  )
}

export async function forceCool(
  userId: number,
  durationHours: number,
): Promise<void> {
  await client.post<ApiEnvelope<null>>(
    `/api/v1/admin/risk/users/${userId}/force-cool`,
    { durationHours },
  )
}

// ---------- 审计日志 ----------

export async function listAuditLogs(params: ListAuditParams): Promise<PageResp<AuditLog>> {
  const resp = await client.get<ApiEnvelope<PageResp<AuditLog>>>(
    '/api/v1/admin/audit/logs',
    { params },
  )
  return resp.data.data
}
