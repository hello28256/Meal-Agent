// pages/meituan/auth.ts
import { meituanApi } from '../../utils/api'
import type { MeituanAccount } from '../../utils/types'

type ScanStatus = 'PENDING' | 'SCANNED' | 'SUCCESS' | 'EXPIRED'

interface PageData {
  account: MeituanAccount
  sessionId: string
  qrCodeUrl: string
  scanStatus: ScanStatus
  creating: boolean
  pollTimer: number | null
  scanStatusText: string
  statusText: Record<MeituanAccount['status'], string>
}

Page<PageData>({
  data: {
    account: { status: 'NOT_BOUND', lastLoginAt: null, expiresAt: null, qrCodeUrl: null },
    sessionId: '',
    qrCodeUrl: '',
    scanStatus: 'PENDING',
    creating: false,
    pollTimer: null,
    scanStatusText: '等待扫码…',
    statusText: {
      ACTIVE: '已绑定 · 可用',
      EXPIRED: '已过期',
      INVALID: '已失效',
      NOT_BOUND: '未绑定',
    },
  },

  onShow() {
    this.loadAccount()
  },

  onUnload() {
    this.stopPolling()
  },

  async loadAccount() {
    try {
      const account = await meituanApi.getMeituanAccount()
      this.setData({ account })
      console.log('[DEBUG] [loadAccount] 美团账号状态:', account.status)
    } catch (err) {
      console.error('[ERROR] [loadAccount] 拉取账号失败:', (err as Error).message)
    }
  },

  async onCreateSession() {
    if (this.data.creating) return
    this.setData({ creating: true })
    try {
      const session = await meituanApi.createMeituanLoginSession()
      this.setData({
        sessionId: session.sessionId,
        qrCodeUrl: session.qrCodeUrl,
        scanStatus: 'PENDING',
        scanStatusText: '等待扫码…',
      })
      this.startPolling()
    } catch (err) {
      console.error('[ERROR] [onCreateSession] 创建扫码会话失败:', (err as Error).message)
      wx.showToast({ title: '创建会话失败', icon: 'none' })
    } finally {
      this.setData({ creating: false })
    }
  },

  startPolling() {
    this.stopPolling()
    const timer = setInterval(() => {
      this.pollOnce()
    }, 2000) as unknown as number
    this.setData({ pollTimer: timer })
  },

  stopPolling() {
    if (this.data.pollTimer) {
      clearInterval(this.data.pollTimer)
      this.setData({ pollTimer: null })
    }
  },

  async pollOnce() {
    if (!this.data.sessionId) {
      this.stopPolling()
      return
    }
    try {
      const res = await meituanApi.pollMeituanLoginSession(this.data.sessionId)
      if (res.status === 'SUCCESS') {
        this.setData({ scanStatusText: '登录成功！' })
        this.stopPolling()
        // 清空会话、刷新账号状态
        this.setData({ sessionId: '', qrCodeUrl: '' })
        await this.loadAccount()
        wx.showToast({ title: '绑定成功', icon: 'success' })
      } else if (res.status === 'SCANNED') {
        this.setData({ scanStatus: 'SCANNED', scanStatusText: '已扫码，请在手机上确认' })
      } else if (res.status === 'EXPIRED') {
        this.stopPolling()
        this.setData({ scanStatus: 'EXPIRED', scanStatusText: '二维码已过期，请重新生成' })
      }
      // PENDING: 继续轮询
    } catch (err) {
      console.warn('[WARN] [pollOnce] 轮询失败:', (err as Error).message)
      // 失败不打断轮询
    }
  },

  onCancel() {
    this.stopPolling()
    this.setData({ sessionId: '', qrCodeUrl: '' })
  },

  async onUnbind() {
    const res = await wx.showModal({
      title: '注销美团账号？',
      content: '将清除本地保存的 Cookie，下次点餐前需重新扫码',
    })
    if (!res.confirm) return
    try {
      await meituanApi.unbindMeituan()
      wx.showToast({ title: '已注销', icon: 'success' })
      this.loadAccount()
    } catch (err) {
      console.error('[ERROR] [onUnbind] 注销失败:', (err as Error).message)
      wx.showToast({ title: '注销失败', icon: 'none' })
    }
  },
})
