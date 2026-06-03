// pages/orders/detail/detail.ts
import { ordersApi } from '../../../utils/api'
import type { Order, OrderStatus } from '../../../utils/types'

interface PageData {
  id: string
  order: Order
  loading: boolean
  paying: boolean
  statusTitle: Record<OrderStatus, string>
  statusDesc: Record<OrderStatus, string>
  statusIcon: Record<OrderStatus, string>
}

/** 调 wx.requestPayment 唤起微信支付（按 ADR 0005 红线 1：仅"唤起"不"代扣"） */
interface WxPayArgs {
  timeStamp: string
  nonceStr: string
  package: string
  signType: 'MD5' | 'HMAC-SHA256' | 'RSA'
  paySign: string
}

Page<PageData>({
  data: {
    id: '',
    order: {
      id: '',
      merchantId: '',
      merchantName: '',
      items: [],
      totalAmount: 0,
      status: 'PENDING',
      screenshotUrl: null,
      createdAt: '',
      updatedAt: '',
    },
    loading: false,
    paying: false,
    statusTitle: {
      PENDING: '处理中',
      ADDED_TO_CART: '待你付款',
      CONFIRMED: '可支付',
      PAID: '已支付',
      COMPLETED: '已完成',
      FAILED: '失败',
      EXPIRED: '已过期',
    },
    statusDesc: {
      PENDING: 'Agent 正在选餐…',
      ADDED_TO_CART: '请尽快确认并付款',
      CONFIRMED: '请在 30 分钟内完成支付',
      PAID: '感谢使用',
      COMPLETED: '订单已结束',
      FAILED: '加购失败，请重试或手动操作',
      EXPIRED: '超时未支付',
    },
    statusIcon: {
      PENDING: '⏳',
      ADDED_TO_CART: '🍱',
      CONFIRMED: '💰',
      PAID: '✅',
      COMPLETED: '🎉',
      FAILED: '❌',
      EXPIRED: '⌛',
    },
  },

  onLoad(options) {
    this.setData({ id: options.id || '' })
    this.load()
  },

  async load() {
    if (!this.data.id) return
    this.setData({ loading: true })
    try {
      const order = await ordersApi.getOrder(this.data.id)
      this.setData({ order })
      console.log('[DEBUG] [load] 订单:', order.id, order.status)
      // 加购成功订单：拉一次性订阅消息授权（按 ADR 0005 §5 "加购成功推订阅消息"）
      if (order.status === 'ADDED_TO_CART') {
        this.requestSubscription()
      }
    } catch (err) {
      console.error('[ERROR] [load] 拉取订单失败:', (err as Error).message)
      wx.showToast({ title: '加载失败', icon: 'none' })
    } finally {
      this.setData({ loading: false })
    }
  },

  /** 申请一次性订阅消息授权（用户同意后服务端才能推一次） */
  requestSubscription() {
    // 模板 ID 需在微信公众平台申请；此处为占位符
    const TEMPLATE_IDS = ['TEMPLATE_ID_PLACEHOLDER']
    wx.requestSubscribeMessage({
      tmplIds: TEMPLATE_IDS,
      success: (res) => {
        console.log('[DEBUG] [requestSubscription] 订阅结果:', res)
        // 真实场景下要把 accept 状态回传后端，后端才能触发推送
      },
      fail: (err) => {
        console.warn('[WARN] [requestSubscription] 订阅失败:', err.errMsg)
      },
    })
  },

  /** 全屏预览截图（红线 5：截图只用于用户自己核对） */
  onPreviewScreenshot() {
    if (!this.data.order.screenshotUrl) return
    wx.previewImage({
      urls: [this.data.order.screenshotUrl],
      current: this.data.order.screenshotUrl,
    })
  },

  /** 确认订单：ADDED_TO_CART → CONFIRMED */
  async onConfirm() {
    try {
      const order = await ordersApi.confirmOrder(this.data.id)
      this.setData({ order })
      wx.showToast({ title: '已确认', icon: 'success' })
    } catch (err) {
      console.error('[ERROR] [onConfirm] 确认失败:', (err as Error).message)
      wx.showToast({ title: '确认失败', icon: 'none' })
    }
  },

  /** 唤起微信支付（绝不在此保存/转发支付凭据） */
  async onPay() {
    if (this.data.paying) return
    this.setData({ paying: true })
    try {
      // 1. 让后端创建微信预支付单（红线 1：只"唤起"SDK，不代扣）
      //    此处直接调 Java 的 /pay/prepay，返回 wx.requestPayment 所需 5 个字段
      const prepay = await this.fetchPrepayParams(this.data.id)
      // 2. 唤起支付
      await this.callWxRequestPayment(prepay)
      // 3. 用户输入密码成功后，刷新订单状态（PAID 由微信回调通知后端，前端被动等）
      wx.showLoading({ title: '等待支付回调…' })
      await this.pollOrderStatus()
      wx.hideLoading()
      wx.showToast({ title: '支付成功', icon: 'success' })
      this.load()
    } catch (err) {
      const msg = (err as Error).message || '支付失败'
      console.error('[ERROR] [onPay]', msg)
      // 用户取消支付 wx.requestPayment 也会 fail，区分提示
      if (/cancel/i.test(msg)) {
        wx.showToast({ title: '已取消', icon: 'none' })
      } else {
        wx.showToast({ title: msg, icon: 'none' })
      }
    } finally {
      this.setData({ paying: false })
    }
  },

  /** 通过现有 request 工具拿预支付参数（不传 userId，由后端从 JWT 拿） */
  async fetchPrepayParams(orderId: string): Promise<WxPayArgs> {
    const { request } = await import('../../../utils/request')
    return request<WxPayArgs>({
      url: `/api/v1/orders/${orderId}/prepay`,
      method: 'POST',
    })
  },

  callWxRequestPayment(args: WxPayArgs): Promise<void> {
    return new Promise((resolve, reject) => {
      wx.requestPayment({
        timeStamp: args.timeStamp,
        nonceStr: args.nonceStr,
        package: args.package,
        signType: args.signType,
        paySign: args.paySign,
        success: () => resolve(),
        fail: (err) => reject(new Error(err.errMsg ?? '支付失败')),
      })
    })
  },

  /** 简单轮询等支付回调（最多 30s，每 2s 一次） */
  async pollOrderStatus() {
    const { ordersApi } = await import('../../../utils/api')
    for (let i = 0; i < 15; i++) {
      await new Promise((r) => setTimeout(r, 2000))
      const order = await ordersApi.getOrder(this.data.id)
      if (order.status === 'PAID' || order.status === 'COMPLETED') return
    }
  },
})
