/** 计费 API（按 ADR 0006 §3） */
import { request } from '../request'

/** 套餐定义（后端 BillingPlan 枚举对齐） */
export type BillingPlan = 'FREE' | 'PRO' | 'TEAM'

export interface PlanInfo {
  plan: BillingPlan
  /** 套餐中文名 */
  name: string
  /** 价格（元/月，FREE 为 0） */
  priceYuan: number
  /** 每日订单上限 */
  dailyOrderLimit: number
  /** 标签卖点 */
  features: string[]
}

/** 当前用户订阅状态 */
export interface SubscriptionStatus {
  plan: BillingPlan
  /** 试用/订阅的开始时间 */
  startedAt: string
  /** 到期时间，FREE 用户为 null */
  expiresAt: string | null
  /** TRIAL 试用 / CARD 卡密 / PAY 微信支付 */
  source: 'TRIAL' | 'CARD' | 'PAY' | null
  /** 是否过期 */
  expired: boolean
  /** 剩余天数（null 表示永久或已过期） */
  remainingDays: number | null
}

/**
 * 拉取套餐清单（FREE/PRO/TEAM）。
 * 后端契约: GET /api/v1/billing/plans -> PlanInfo[]
 */
export function listPlans(): Promise<PlanInfo[]> {
  return request<PlanInfo[]>({ url: '/api/v1/billing/plans' })
}

/** 拉取当前订阅状态 */
export function getMySubscription(): Promise<SubscriptionStatus> {
  return request<SubscriptionStatus>({ url: '/api/v1/billing/me' })
}

/**
 * 兑换卡密。后端负责原子校验 + 激活（防重复使用）。
 * 注：实际付费由后端走微信支付, 客户端只"唤起"支付 SDK, 严禁代扣（红线 1）。
 */
export function redeemCode(code: string): Promise<SubscriptionStatus> {
  return request<SubscriptionStatus>({
    url: '/api/v1/billing/redeem',
    method: 'POST',
    data: { code: code.trim().toUpperCase() },
  })
}
