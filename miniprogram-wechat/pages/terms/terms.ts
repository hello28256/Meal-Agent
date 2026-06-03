// pages/terms/terms.ts
// 用户协议 (按 ADR 0006 §6 合规)
Page({
  data: {
    version: '1.0.0',
    updatedAt: '2026-06-03',
  },

  onLoad() {
    wx.setNavigationBarTitle({ title: '用户协议' })
  },

  goPrivacy() {
    wx.navigateTo({ url: '/pages/privacy/privacy' })
  },
})
