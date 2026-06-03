// pages/schedule/schedule.ts
import { scheduleApi } from '../../utils/api'
import type { ScheduleJob } from '../../utils/types'

interface MealChip {
  label: string
  value: 'BREAKFAST' | 'LUNCH' | 'DINNER'
}

interface PageData {
  jobs: ScheduleJob[]
  loading: boolean
  submitting: boolean
  weekdayLabels: string[]
  weekdayIndex: number
  /** picker 选中的 weekday（1-7，1=周一） */
  weekday: number
  timeValue: string
  mealType: 'BREAKFAST' | 'LUNCH' | 'DINNER'
  mealTypes: MealChip[]
}

Page<PageData>({
  data: {
    jobs: [],
    loading: false,
    submitting: false,
    weekdayLabels: ['周一', '周二', '周三', '周四', '周五', '周六', '周日'],
    weekdayIndex: 0,
    weekday: 1,
    timeValue: '12:00',
    mealType: 'LUNCH',
    mealTypes: [
      { label: '早餐', value: 'BREAKFAST' },
      { label: '午餐', value: 'LUNCH' },
      { label: '晚餐', value: 'DINNER' },
    ],
  },

  onShow() {
    this.load()
  },

  async load() {
    this.setData({ loading: true })
    try {
      const jobs = await scheduleApi.listSchedules()
      this.setData({ jobs })
      console.log('[DEBUG] [load] 定时任务数:', jobs.length)
    } catch (err) {
      console.error('[ERROR] [load] 拉取定时失败:', (err as Error).message)
      wx.showToast({ title: '加载失败', icon: 'none' })
    } finally {
      this.setData({ loading: false })
    }
  },

  onWeekdayChange(e: WechatMiniprogram.PickerChange) {
    const index = Number(e.detail.value)
    // 微信 picker 返回 index，转回 weekday 1-7
    this.setData({ weekdayIndex: index, weekday: index + 1 })
  },

  onTimeChange(e: WechatMiniprogram.PickerChange) {
    this.setData({ timeValue: e.detail.value })
  },

  onMealTypeChange(e: WechatMiniprogram.Tap) {
    const value = e.currentTarget.dataset.value as PageData['mealType']
    this.setData({ mealType: value })
  },

  async onAdd() {
    if (this.data.submitting) return
    this.setData({ submitting: true })
    try {
      await scheduleApi.createSchedule({
        weekday: this.data.weekday,
        time: this.data.timeValue,
        mealType: this.data.mealType,
        enabled: true,
      })
      wx.showToast({ title: '已添加', icon: 'success' })
      this.load()
    } catch (err) {
      console.error('[ERROR] [onAdd] 添加失败:', (err as Error).message)
      wx.showToast({ title: '添加失败', icon: 'none' })
    } finally {
      this.setData({ submitting: false })
    }
  },

  async onToggle(e: WechatMiniprogram.SwitchChange) {
    const id = e.currentTarget.dataset.id as string
    const enabled = e.detail.value
    try {
      await scheduleApi.updateSchedule(id, { enabled })
      this.load()
    } catch (err) {
      console.error('[ERROR] [onToggle] 切换失败:', (err as Error).message)
      wx.showToast({ title: '切换失败', icon: 'none' })
    }
  },

  async onDelete(e: WechatMiniprogram.Tap) {
    const id = e.currentTarget.dataset.id as string
    const res = await wx.showModal({ title: '确认删除？', content: '删除后不再触发该定时' })
    if (!res.confirm) return
    try {
      await scheduleApi.deleteSchedule(id)
      wx.showToast({ title: '已删除', icon: 'success' })
      this.load()
    } catch (err) {
      console.error('[ERROR] [onDelete] 删除失败:', (err as Error).message)
      wx.showToast({ title: '删除失败', icon: 'none' })
    }
  },
})
