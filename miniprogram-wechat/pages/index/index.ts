// pages/index/index.ts
import { request } from '../../utils/request'
import { auth } from '../../utils/auth'
import type { ServiceHealth } from '../../utils/types'

Page({
  data: {
    javaHealth: null as ServiceHealth | null,
    loading: false,
    isAuthenticated: false,
  },

  onShow() {
    // 每次显示都刷新登录态（登录/登出后回到首页要立刻反映）
    this.setData({ isAuthenticated: auth.isAuthenticated() })
    if (this.data.javaHealth === null) this.refresh()
  },

  onLoad() {
    this.refresh()
  },

  async refresh() {
    this.setData({ loading: true })
    try {
      const data = await request<ServiceHealth>({ url: '/api/v1/health' })
      this.setData({ javaHealth: data })
      console.log('[DEBUG] [refresh] 后端状态:', data)
    } catch (err) {
      console.warn('[WARN] [refresh] 后端不可达:', (err as Error).message)
      this.setData({ javaHealth: null })
      wx.showToast({ title: '后端不可达', icon: 'none' })
    } finally {
      this.setData({ loading: false })
    }
  },

  goAbout() {
    wx.navigateTo({ url: '/pages/about/about' })
  },

  goLogin() {
    wx.navigateTo({ url: '/pages/login/login' })
  },

  /** 访问需要登录的页面：未登录先跳登录 */
  guardAndGo(url: string) {
    if (!auth.isAuthenticated()) {
      auth.redirectToLogin()
      return
    }
    wx.navigateTo({ url })
  },

  goSchedule() {
    this.guardAndGo('/pages/schedule/schedule')
  },
  goPreference() {
    this.guardAndGo('/pages/preference/preference')
  },
  goOrders() {
    this.guardAndGo('/pages/orders/orders')
  },
  goMeituan() {
    this.guardAndGo('/pages/meituan/auth')
  },
  goBilling() {
    this.guardAndGo('/pages/billing/billing')
  },
  goPrivacy() {
    wx.navigateTo({ url: '/pages/privacy/privacy' })
  },
})
