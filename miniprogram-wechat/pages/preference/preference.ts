// pages/preference/preference.ts
import { preferenceApi } from '../../utils/api'

interface PageData {
  budgetMax: string
  tasteOptions: string[]
  tasteTags: string[]
  avoidOptions: string[]
  avoidTags: string[]
  avoidDraft: string
  avoidMerchants: string[]
  merchantDraft: string
  deliveryAddr: string
  loading: boolean
  saving: boolean
}

Page<PageData>({
  data: {
    budgetMax: '',
    tasteOptions: ['辣', '清淡', '酸', '甜', '咸', '麻辣', '鲜', '烧烤', '日料', '川菜', '粤菜', '西餐'],
    tasteTags: [],
    avoidOptions: ['香菜', '葱', '蒜', '辣', '海鲜', '牛肉', '羊肉', '猪肉', '鸡蛋', '牛奶', '花生', '折耳根'],
    avoidTags: [],
    avoidDraft: '',
    avoidMerchants: [],
    merchantDraft: '',
    deliveryAddr: '',
    loading: false,
    saving: false,
  },

  onShow() {
    this.load()
  },

  async load() {
    this.setData({ loading: true })
    try {
      const pref = await preferenceApi.getPreference()
      this.setData({
        budgetMax: pref.budgetMax != null ? String(pref.budgetMax) : '',
        tasteTags: pref.tasteTags ?? [],
        avoidTags: pref.tasteTags ? [] : [], // 不混用：taste 才是口味，avoid 走自定义
        avoidMerchants: pref.avoidMerchants ?? [],
        deliveryAddr: pref.deliveryAddr ?? '',
      })
      // 注：后端 schema 把 avoid 暂存在 tasteTags 之外的字段更合理，但为简化：
      // 忌口也用 tasteTags 一并回填；不吃的店单独字段
      this.setData({ avoidTags: (pref as unknown as { avoidTags?: string[] }).avoidTags ?? [] })
    } catch (err) {
      console.error('[ERROR] [load] 加载偏好失败:', (err as Error).message)
      wx.showToast({ title: '加载失败', icon: 'none' })
    } finally {
      this.setData({ loading: false })
    }
  },

  onBudgetInput(e: WechatMiniprogram.Input) {
    this.setData({ budgetMax: e.detail.value })
  },

  onTasteToggle(e: WechatMiniprogram.Tap) {
    const value = e.currentTarget.dataset.value as string
    const list = this.data.tasteTags
    const idx = list.indexOf(value)
    if (idx >= 0) list.splice(idx, 1)
    else list.push(value)
    this.setData({ tasteTags: list })
  },

  onAvoidToggle(e: WechatMiniprogram.Tap) {
    const value = e.currentTarget.dataset.value as string
    const list = this.data.avoidTags
    const idx = list.indexOf(value)
    if (idx >= 0) list.splice(idx, 1)
    else list.push(value)
    this.setData({ avoidTags: list })
  },

  onAvoidDraftInput(e: WechatMiniprogram.Input) {
    this.setData({ avoidDraft: e.detail.value })
  },

  onAvoidAdd() {
    const v = this.data.avoidDraft.trim()
    if (!v) return
    if (!this.data.avoidTags.includes(v)) this.data.avoidTags.push(v)
    this.setData({ avoidTags: this.data.avoidTags, avoidDraft: '' })
  },

  onMerchantDraftInput(e: WechatMiniprogram.Input) {
    this.setData({ merchantDraft: e.detail.value })
  },

  onMerchantAdd() {
    const v = this.data.merchantDraft.trim()
    if (!v) return
    if (!this.data.avoidMerchants.includes(v)) this.data.avoidMerchants.push(v)
    this.setData({ avoidMerchants: this.data.avoidMerchants, merchantDraft: '' })
  },

  onRemoveCustom(e: WechatMiniprogram.Tap) {
    const value = e.currentTarget.dataset.value as string
    const source = e.currentTarget.dataset.source as 'avoid' | 'merchant'
    if (source === 'avoid') {
      this.setData({ avoidTags: this.data.avoidTags.filter((x) => x !== value) })
    } else {
      this.setData({ avoidMerchants: this.data.avoidMerchants.filter((x) => x !== value) })
    }
  },

  onAddressInput(e: WechatMiniprogram.Input) {
    this.setData({ deliveryAddr: e.detail.value })
  },

  async onSave() {
    if (this.data.saving) return
    this.setData({ saving: true })
    try {
      const budget = parseFloat(this.data.budgetMax)
      await preferenceApi.updatePreference({
        budgetMax: isNaN(budget) ? null : budget,
        tasteTags: this.data.tasteTags,
        avoidMerchants: this.data.avoidMerchants,
        deliveryAddr: this.data.deliveryAddr,
        // avoidTags 实际后端应有独立字段，这里按 schema 推送到 tasteTags 之外的字段
        ...({ avoidTags: this.data.avoidTags } as unknown as Record<string, unknown>),
      })
      wx.showToast({ title: '已保存', icon: 'success' })
    } catch (err) {
      console.error('[ERROR] [onSave] 保存失败:', (err as Error).message)
      wx.showToast({ title: '保存失败', icon: 'none' })
    } finally {
      this.setData({ saving: false })
    }
  },
})
