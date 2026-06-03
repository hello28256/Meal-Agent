// pages/billing/billing.ts
// 计费页 (按 ADR 0006 §3 订阅制计费)
import { billingApi, type BillingPlan, type PlanInfo, type SubscriptionStatus } from '../../utils/api'

interface PageData {
  plans: PlanInfo[]
  sub: SubscriptionStatus | null
  currentPlan: BillingPlan
  currentPlanLabel: string
  subSourceLabel: string
  codeInput: string
  redeeming: boolean
  planLabelMap: Record<BillingPlan, string>
  sourceLabelMap: Record<NonNullable<SubscriptionStatus['source']>, string>
}

Page<PageData>({
  data: {
    plans: [],
    sub: null,
    currentPlan: 'FREE',
    currentPlanLabel: '免费版',
    subSourceLabel: '-',
    codeInput: '',
    redeeming: false,
    planLabelMap: { FREE: '免费版', PRO: '专业版', TEAM: '团队版' },
    sourceLabelMap: { TRIAL: '试用', CARD: '卡密', PAY: '微信支付' },
  },

  onShow() {
    this.load()
  },

  async load() {
    try {
      const [plans, sub] = await Promise.all([
        billingApi.listPlans(),
        billingApi.getMySubscription(),
      ])
      this.setData({
        plans,
        sub,
        currentPlan: sub.plan,
        currentPlanLabel: this.data.planLabelMap[sub.plan],
        subSourceLabel: sub.source ? this.data.sourceLabelMap[sub.source] : '系统默认',
      })
    } catch (err) {
      console.error('[ERROR] [load] 加载计费页失败:', (err as Error).message)
      // 离线时给一组静态默认, 不阻塞 UI
      this.setData({
        plans: [
          { plan: 'FREE', name: '免费版', priceYuan: 0, dailyOrderLimit: 1, features: ['7 天免费试用', '每天 1 单上限'] },
          { plan: 'PRO', name: '专业版', priceYuan: 19, dailyOrderLimit: 5, features: ['每天 5 单', '智能拟人化增强', '优先客服'] },
          { plan: 'TEAM', name: '团队版', priceYuan: 99, dailyOrderLimit: 999, features: ['无限单', '团队管理', '优先风控资源'] },
        ],
      })
    }
  },

  onCodeInput(e: WechatMiniprogram.Input) {
    this.setData({ codeInput: e.detail.value.toUpperCase() })
  },

  async onRedeem() {
    const code = this.data.codeInput.trim()
    if (!code) {
      wx.showToast({ title: '请输入卡密', icon: 'none' })
      return
    }
    if (this.data.redeeming) return
    this.setData({ redeeming: true })
    try {
      const sub = await billingApi.redeemCode(code)
      this.setData({
        sub,
        currentPlan: sub.plan,
        currentPlanLabel: this.data.planLabelMap[sub.plan],
        subSourceLabel: sub.source ? this.data.sourceLabelMap[sub.source] : '-',
        codeInput: '',
      })
      wx.showToast({ title: '兑换成功', icon: 'success' })
    } catch (err) {
      console.error('[ERROR] [onRedeem] 兑换失败:', (err as Error).message)
      wx.showToast({ title: (err as Error).message || '兑换失败', icon: 'none' })
    } finally {
      this.setData({ redeeming: false })
    }
  },

  onPlanTap(e: WechatMiniprogram.Tap) {
    const plan = e.currentTarget.dataset.plan as BillingPlan
    if (plan === 'FREE') {
      // 降级到 FREE 不走支付, 直接确认
      wx.showModal({
        title: '降级到免费版',
        content: '降级后将立即失去专业版/团队版权益, 确定吗?',
        confirmText: '确定降级',
        cancelText: '取消',
        confirmColor: '#f53f3f',
        success: (res) => {
          if (res.confirm) {
            wx.showToast({ title: '请联系客服降级', icon: 'none' })
          }
        },
      })
      return
    }
    // PRO / TEAM 走微信支付, 唤起后端下单接口
    // 注: 实际唤起逻辑由后端返回 prepay 参数 + wx.requestPayment (红线 1: 不代付)
    wx.showModal({
      title: `订阅 ${this.data.planLabelMap[plan]}`,
      content: '支付将在微信内完成, 本应用不接触您的支付密码',
      confirmText: '去支付',
      success: (res) => {
        if (res.confirm) {
          wx.showToast({ title: '支付功能开发中', icon: 'none' })
        }
      },
    })
  },
})
