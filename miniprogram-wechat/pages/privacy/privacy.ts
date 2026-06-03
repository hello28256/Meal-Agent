// pages/privacy/privacy.ts
// 隐私政策 (按 ADR 0006 §6 PIPL 合规)
const app = getApp<IAppOption>()

Page({
  data: {
    version: '1.0.0',
    updatedAt: '2026-06-03',
  },

  onLoad() {
    wx.setNavigationBarTitle({ title: '隐私政策' })
  },

  goTerms() {
    wx.navigateTo({ url: '/pages/terms/terms' })
  },

  goAccountDelete() {
    wx.navigateTo({ url: '/pages/account-delete/account-delete' })
  },
})
