/** 定时任务 API（按 ADR 0005 §3） */
import { request } from '../request'
import type { ScheduleJob } from '../types'

export interface CreateSchedulePayload {
  /** 周几 1-7（周一-周日） */
  weekday: number
  /** 24h 时间，例如 "12:00" */
  time: string
  mealType: 'BREAKFAST' | 'LUNCH' | 'DINNER'
  enabled?: boolean
}

export function listSchedules() {
  return request<ScheduleJob[]>({ url: '/api/v1/schedules' })
}

export function createSchedule(payload: CreateSchedulePayload) {
  return request<ScheduleJob>({
    url: '/api/v1/schedules',
    method: 'POST',
    data: payload,
  })
}

export function updateSchedule(id: string, payload: Partial<CreateSchedulePayload> & { enabled?: boolean }) {
  return request<ScheduleJob>({
    url: `/api/v1/schedules/${id}`,
    method: 'PUT',
    data: payload,
  })
}

export function deleteSchedule(id: string) {
  return request<void>({
    url: `/api/v1/schedules/${id}`,
    method: 'DELETE',
  })
}

/** 把 "周二 12:00 午餐" 翻译成 cron 表达式（Asia/Shanghai） */
export function weekdayTimeToCron(weekday: number, time: string): string {
  const [hh, mm] = time.split(':').map(Number)
  return `0 ${mm} ${hh} * * ${weekday}`
}
