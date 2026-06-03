/**
 * 计费 API (按 ADR 0006 §3 订阅制)
 * - 套餐: 全局静态 (FREE/PRO/TEAM), 无需分页
 * - 订阅: 拉全量用户当前订阅, 支持套餐/到期时间过滤
 * - 卡密: 生成/列表/作废
 * - 退款: 管理员代用户发起退款
 * <p>
 * 多租户: 列表默认查所有用户, 单条指定 userId
 */
import client, { type ApiEnvelope } from './client'
import type { PageResp } from './users'

export type BillingPlan = 'FREE' | 'PRO' | 'TEAM'

export interface PlanInfo {
  plan: BillingPlan
  name: string
  priceYuan: number
  dailyOrderLimit: number
  features: string[]
}

export interface SubscriptionRow {
  id: number
  userId: number
  userNickname?: string
  plan: BillingPlan
  startedAt: string
  expiresAt: string | null
  source: 'TRIAL' | 'CARD' | 'PAY' | null
  cardId?: number | null
  payOrderId?: number | null
  createdAt: string
}

export interface RedeemCode {
  id: number
  code: string
  plan: BillingPlan
  durationDays: number
  status: 'UNUSED' | 'USED' | 'EXPIRED' | 'VOIDED'
  usedBy?: number | null
  usedAt?: string | null
  createdAt: string
}

export interface ListSubscriptionsParams {
  plan?: BillingPlan
  page?: number
  size?: number
}

export interface ListRedeemCodesParams {
  plan?: BillingPlan
  status?: 'UNUSED' | 'USED' | 'EXPIRED' | 'VOIDED'
  page?: number
  size?: number
}

// ---------- 套餐 ----------

export async function listPlans(): Promise<PlanInfo[]> {
  const resp = await client.get<ApiEnvelope<PlanInfo[]>>('/api/v1/billing/plans')
  return resp.data.data
}

// ---------- 订阅 ----------

export async function listSubscriptions(
  params: ListSubscriptionsParams,
): Promise<PageResp<SubscriptionRow>> {
  const resp = await client.get<ApiEnvelope<PageResp<SubscriptionRow>>>(
    '/api/v1/admin/billing/subscriptions',
    { params },
  )
  return resp.data.data
}

export async function changeSubscription(
  userId: number,
  plan: BillingPlan,
  days: number,
): Promise<void> {
  await client.post<ApiEnvelope<null>>(
    `/api/v1/admin/billing/users/${userId}/change`,
    { plan, days },
  )
}

export async function refundUser(
  userId: number,
  reason: string,
): Promise<{ refundYuan: number }> {
  const resp = await client.post<ApiEnvelope<{ refundYuan: number }>>(
    `/api/v1/admin/billing/users/${userId}/refund`,
    { reason },
  )
  return resp.data.data
}

// ---------- 卡密 ----------

export async function listRedeemCodes(
  params: ListRedeemCodesParams,
): Promise<PageResp<RedeemCode>> {
  const resp = await client.get<ApiEnvelope<PageResp<RedeemCode>>>(
    '/api/v1/admin/billing/redeem-codes',
    { params },
  )
  return resp.data.data
}

export interface GenerateCodesParams {
  plan: BillingPlan
  durationDays: number
  count: number
}

export async function generateRedeemCodes(
  params: GenerateCodesParams,
): Promise<RedeemCode[]> {
  const resp = await client.post<ApiEnvelope<RedeemCode[]>>(
    '/api/v1/admin/billing/redeem-codes/generate',
    params,
  )
  return resp.data.data
}

export async function voidRedeemCode(id: number): Promise<void> {
  await client.post<ApiEnvelope<null>>(`/api/v1/admin/billing/redeem-codes/${id}/void`)
}
