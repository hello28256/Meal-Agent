/** 偏好设置 API（按 ADR 0005 §7 user_preference 表） */
import { request } from '../request'
import type { UserPreference } from '../types'

export function getPreference() {
  return request<UserPreference>({ url: '/api/v1/preferences' })
}

export function updatePreference(payload: Partial<Omit<UserPreference, 'updatedAt'>>) {
  return request<UserPreference>({
    url: '/api/v1/preferences',
    method: 'PUT',
    data: payload,
  })
}
