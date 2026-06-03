// pages/orders/orders.ts
import { ordersApi } from '../../utils/api'
import type { Order, OrderStatus } from '../../utils/types'

interface Tab {
  label: string
  /** 'ALL' 不传给后端 */
  value: 'ALL' | OrderStatus
}

interface PageData {
  tabs: Tab[]
  activeTab: 'ALL' | OrderStatus
  orders: Order[]
  loading: boolean
  statusLabel: Record<OrderStatus, string>
}

Page<PageData>({
  data: {
    tabs: [
      { label: '待付款', value: 'ADDED_TO_CART' },
      { label: '已完成', value: 'COMPLETED' },
      { label: '全部', value: 'ALL' },
    ],
    activeTab: 'ADDED_TO_CART',
    orders: [],
    loading: false,
    statusLabel: {
      PENDING: '待处理',
      ADDED_TO_CART: '待付款',
      CONFIRMED: '已确认',
      PAID: '已支付',
      COMPLETED: '已完成',
      FAILED: '失败',
      EXPIRED: '已过期',
    },
  },

  onShow() {
    this.load()
  },

  async load() {
    this.setData({ loading: true })
    try {
      const status = this.data.activeTab === 'ALL' ? undefined : this.data.activeTab
      const orders = await ordersApi.listOrders(status)
      this.setData({ orders })
      console.log('[DEBUG] [load] 订单数:', orders.length, 'tab:', this.data.activeTab)
    } catch (err) {
      console.error('[ERROR] [load] 拉取订单失败:', (err as Error).message)
      wx.showToast({ title: '加载失败', icon: 'none' })
    } finally {
      this.setData({ loading: false })
    }
  },

  onTabChange(e: WechatMiniprogram.Tap) {
    const value = e.currentTarget.dataset.value as PageData['activeTab']
    this.setData({ activeTab: value })
    this.load()
  },

  onOrderTap(e: WechatMiniprogram.Tap) {
    const id = e.currentTarget.dataset.id as string
    wx.navigateTo({ url: `/pages/orders/detail/detail?id=${id}` })
  },
})
