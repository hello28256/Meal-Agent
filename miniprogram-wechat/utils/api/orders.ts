/** 订单 API（按 ADR 0005 §5） */
import { request } from '../request'
import type { Order, OrderStatus } from '../types'

export function listOrders(status?: OrderStatus) {
  return request<Order[]>({
    url: '/api/v1/orders',
    data: status ? { status } : undefined,
  })
}

export function getOrder(id: string) {
  return request<Order>({ url: `/api/v1/orders/${id}` })
}

/** 确认订单（用户看完截图后点"去支付"前的最后一步） */
export function confirmOrder(id: string) {
  return request<Order>({
    url: `/api/v1/orders/${id}/confirm`,
    method: 'POST',
  })
}
