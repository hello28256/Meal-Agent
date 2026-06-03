/**
 * 订单 API（按 ADR 0005 §5）
 * - 列表: 分页 + 状态筛选, 强 userId 隔离
 * - 详情: 含截图 + VLM 决策日志
 * - 管理员视角: 通过 X-User-Id 头可越权查看某用户订单
 */
import client, { type ApiEnvelope } from './client'
import type { PageResp } from './users'

export interface OrderItem {
  sku?: string
  name: string
  qty: number
  price?: number
}

export interface Order {
  id: number
  userId: number
  merchantId: string
  merchantName?: string
  items: OrderItem[]
  totalAmount?: number
  status: string
  screenshotUrl?: string
  wxPrepayId?: string
  wxTransactionId?: string
  expireAt?: string
  createdAt: string
  updatedAt: string
}

export interface VlmLogEntry {
  step: string
  prompt: string
  response: string
  cost?: number
  timestamp: string
}

export interface OrderDetail extends Order {
  vlmLogs?: VlmLogEntry[]
  userNickname?: string
}

export interface ListOrdersParams {
  userId?: number
  status?: string
  page?: number
  size?: number
}

export async function listOrders(params: ListOrdersParams): Promise<PageResp<Order>> {
  const headers: Record<string, string> = {}
  if (params.userId) headers['X-User-Id'] = String(params.userId)
  const resp = await client.get<ApiEnvelope<PageResp<Order>>>('/api/v1/orders', {
    params: { status: params.status, page: params.page, size: params.size },
    headers,
  })
  return resp.data.data
}

export async function getOrder(id: number, userId?: number): Promise<OrderDetail> {
  const headers: Record<string, string> = {}
  if (userId) headers['X-User-Id'] = String(userId)
  const resp = await client.get<ApiEnvelope<OrderDetail>>(`/api/v1/orders/${id}`, { headers })
  return resp.data.data
}
