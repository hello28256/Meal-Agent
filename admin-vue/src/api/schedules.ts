/**
 * 调度 API（按 ADR 0005 §3）
 * - 列表: Quartz 任务定义 + 最近一次触发状态
 * - 详情: 任务定义 + 关联 instance 历史
 * - 暂停/恢复: 改 enabled 标志, 同步触发 Quartz Trigger
 * - 管理员视角: X-User-Id 头越权查看某用户任务
 */
import client, { type ApiEnvelope } from './client'

export interface ScheduleJob {
  id: number
  userId: number
  name: string
  cronExpr: string
  mealType: string
  enabled: boolean
  nextFireTime?: string
  lastFireTime?: string
  createdAt: string
  updatedAt: string
}

export interface ScheduleInstance {
  id: number
  jobId: number
  userId: number
  scheduledTime: string
  startTime?: string
  endTime?: string
  status: string // PENDING / TRIGGERED / RUNNING / SUCCESS / FAILED / PAUSED / RETRY_WAIT
  retryCount: number
  errorMessage?: string
}

export interface ScheduleDetail extends ScheduleJob {
  userNickname?: string
  instances?: ScheduleInstance[]
}

export interface ListSchedulesParams {
  userId?: number
  enabled?: boolean
}

export async function listSchedules(params: ListSchedulesParams): Promise<ScheduleJob[]> {
  const headers: Record<string, string> = {}
  if (params.userId) headers['X-User-Id'] = String(params.userId)
  const resp = await client.get<ApiEnvelope<ScheduleJob[]>>('/api/v1/schedules', {
    params: { enabled: params.enabled },
    headers,
  })
  return resp.data.data
}

export async function getSchedule(id: number, userId?: number): Promise<ScheduleDetail> {
  const headers: Record<string, string> = {}
  if (userId) headers['X-User-Id'] = String(userId)
  const resp = await client.get<ApiEnvelope<ScheduleDetail>>(`/api/v1/schedules/${id}`, {
    headers,
  })
  return resp.data.data
}

export async function pauseSchedule(id: number, userId?: number): Promise<void> {
  const headers: Record<string, string> = {}
  if (userId) headers['X-User-Id'] = String(userId)
  await client.put<ApiEnvelope<ScheduleJob>>(
    `/api/v1/schedules/${id}`,
    { enabled: false },
    { headers },
  )
}

export async function resumeSchedule(id: number, userId?: number): Promise<void> {
  const headers: Record<string, string> = {}
  if (userId) headers['X-User-Id'] = String(userId)
  await client.put<ApiEnvelope<ScheduleJob>>(
    `/api/v1/schedules/${id}`,
    { enabled: true },
    { headers },
  )
}

export async function listScheduleInstances(
  id: number,
  userId?: number,
): Promise<ScheduleInstance[]> {
  const headers: Record<string, string> = {}
  if (userId) headers['X-User-Id'] = String(userId)
  const resp = await client.get<ApiEnvelope<ScheduleInstance[]>>(
    `/api/v1/schedules/${id}/instances`,
    { headers },
  )
  return resp.data.data
}
