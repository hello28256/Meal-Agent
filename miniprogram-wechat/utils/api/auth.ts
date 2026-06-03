/** 鉴权相关 API（按 ADR 0005 §1） */
import { request } from '../request'
import type { WxLoginResult } from '../types'

/** 微信小程序登录：wx.login() code → 后端换 JWT */
export function wxLogin(code: string, userInfo?: { nickname: string; avatarUrl: string }) {
  return request<WxLoginResult>({
    url: '/api/v1/auth/wx-login',
    method: 'POST',
    data: {
      code,
      nickname: userInfo?.nickname,
      avatarUrl: userInfo?.avatarUrl,
    },
    skipAuthRedirect: true,
  })
}

/** 刷新 access token（refresh 一次性 + 旋转） */
export function refreshToken(refreshToken: string) {
  return request<WxLoginResult>({
    url: '/api/v1/auth/refresh',
    method: 'POST',
    data: { refreshToken },
    skipAuthRedirect: true,
  })
}
