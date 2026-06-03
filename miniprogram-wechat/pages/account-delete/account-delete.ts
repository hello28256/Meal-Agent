// pages/account-delete/account-delete.ts
// 账号删除 / 撤回同意 (按 ADR 0006 §6 PIPL)
import { privacyApi } from '../../utils/api'
import { auth } from '../../utils/auth'

Page({
  data: {
    agreed: false,
    reason: '',
    deleting: false,
  },

  onAgreeToggle() {
    this.setData({ agreed: !this.data.agreed })
  },

  onReasonInput(e: WechatMiniprogram.Input) {
    this.setData({ reason: e.detail.value })
  },

  onCancel() {
    wx.navigateBack({ delta: 1 })
  },

  async onDelete() {
    if (!this.data.agreed) return
    if (this.data.deleting) return

    // 二次确认弹窗, 避免误触
    const confirmed = await new Promise<boolean>((resolve) => {
      wx.showModal({
        title: '确认删除',
        content: '此操作不可恢复, 确认永久删除账号?',
        confirmText: '确认删除',
        confirmColor: '#f53f3f',
        cancelText: '取消',
        success: (res) => resolve(res.confirm),
        fail: () => resolve(false),
      })
    })
    if (!confirmed) return

    this.setData({ deleting: true })
    try {
      await privacyApi.requestAccountDeletion(this.data.reason || undefined)
      // 清理本地鉴权态, 强制重新登录 (重新登录时后端会拒绝, 提示账号已删除)
      auth.clear()
      wx.showToast({ title: '账号已删除', icon: 'success' })
      setTimeout(() => {
        wx.reLaunch({ url: '/pages/index/index' })
      }, 1000)
    } catch (err) {
      console.error('[ERROR] [onDelete] 删除失败:', (err as Error).message)
      wx.showToast({ title: (err as Error).message || '删除失败', icon: 'none' })
      this.setData({ deleting: false })
    }
  },
})
