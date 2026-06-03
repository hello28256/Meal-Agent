/** 美团账号授权 API（按 ADR 0005 §2 Cookie 加密 + §6 auth 模块） */
import { request } from '../request'
import type { MeituanAccount } from '../types'

/** 查询美团账号状态（每个用户一个，cookie AES-GCM 加密存） */
export function getMeituanAccount() {
  return request<MeituanAccount>({ url: '/api/v1/meituan/account' })
}

/** 申请新的扫码登录会话，返回二维码 URL（前端展示，用户用美团 App 扫） */
export function createMeituanLoginSession() {
  return request<{ sessionId: string; qrCodeUrl: string; expiresIn: number }>({
    url: '/api/v1/meituan/login-session',
    method: 'POST',
  })
}

/** 轮询扫码登录状态 */
export function pollMeituanLoginSession(sessionId: string) {
  return request<{ status: 'PENDING' | 'SCANNED' | 'SUCCESS' | 'EXPIRED' }>({
    url: `/api/v1/meituan/login-session/${sessionId}`,
  })
}

/** 注销美团账号（清除 cookie，要求重新扫码） */
export function unbindMeituan() {
  return request<void>({
    url: '/api/v1/meituan/account',
    method: 'DELETE',
  })
}
