/** 统一返回壳（按 ADR 0002） */
export interface ApiEnvelope<T> {
  code: number
  message: string
  data: T
}

export interface ServiceHealth {
  service: string
  version: string
  status: string
  timestamp: string
}

/** JWT claims（按 ADR 0005: userId / role / clientType / jti） */
export interface JwtClaims {
  userId: string
  role: 'USER' | 'ADMIN' | 'JOB'
  clientType: 'MP' | 'WEB' | 'JOB'
  jti: string
  /** 过期时间戳（秒） */
  exp: number
}

/** 微信登录返回（双 token） */
export interface WxLoginResult {
  accessToken: string
  refreshToken: string
  /** access 剩余秒数 */
  expiresIn: number
  user: {
    id: string
    nickname: string
    avatarUrl: string | null
  }
}

/** 定时任务 */
export interface ScheduleJob {
  id: string
  /** cron 表达式，例如 "0 0 12 * * 2" */
  cron: string
  /** 周几-时间-餐段的可读描述 */
  label: string
  /** 餐段: 早餐/午餐/晚餐 */
  mealType: 'BREAKFAST' | 'LUNCH' | 'DINNER'
  enabled: boolean
  nextFireTime: string | null
  createdAt: string
}

/** 偏好设置 */
export interface UserPreference {
  budgetMax: number | null
  tasteTags: string[]
  avoidMerchants: string[]
  deliveryAddr: string
  updatedAt: string
}

/** 订单状态机（按 ADR 0005 §5） */
export type OrderStatus =
  | 'PENDING'
  | 'ADDED_TO_CART'
  | 'CONFIRMED'
  | 'PAID'
  | 'COMPLETED'
  | 'FAILED'
  | 'EXPIRED'

export interface OrderItem {
  name: string
  price: number
  quantity: number
}

export interface Order {
  id: string
  merchantId: string
  merchantName: string
  items: OrderItem[]
  totalAmount: number
  status: OrderStatus
  screenshotUrl: string | null
  createdAt: string
  updatedAt: string
}

/** 美团账号 */
export interface MeituanAccount {
  status: 'ACTIVE' | 'EXPIRED' | 'INVALID' | 'NOT_BOUND'
  lastLoginAt: string | null
  expiresAt: string | null
  /** 扫码登录用：二维码 URL */
  qrCodeUrl: string | null
}
