/**
 * JWT 存取 + 过期判断 + 跳登录
 * 按 ADR 0005 §1：双 token（access 2h / refresh 30d）
 */
import type { JwtClaims } from './types'

const STORAGE_KEY_ACCESS = 'mealagent.accessToken'
const STORAGE_KEY_REFRESH = 'mealagent.refreshToken'
const STORAGE_KEY_USER = 'mealagent.user'

interface StoredUser {
  id: string
  nickname: string
  avatarUrl: string | null
}

/** base64 字符表 */
const B64_CHARS = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/'

/** 轻量 base64 解码（微信小程序无 atob，避免依赖 wx API 名字漂移） */
function base64Decode(input: string): Uint8Array {
  const cleaned = input.replace(/[^A-Za-z0-9+/=]/g, '')
  const pad = cleaned.endsWith('==') ? 2 : cleaned.endsWith('=') ? 1 : 0
  const len = (cleaned.length / 4) * 3 - pad
  const out = new Uint8Array(len)
  let p = 0
  for (let i = 0; i < cleaned.length; i += 4) {
    const c1 = B64_CHARS.indexOf(cleaned[i])
    const c2 = B64_CHARS.indexOf(cleaned[i + 1])
    const c3 = cleaned[i + 2] === '=' ? 0 : B64_CHARS.indexOf(cleaned[i + 2])
    const c4 = cleaned[i + 3] === '=' ? 0 : B64_CHARS.indexOf(cleaned[i + 3])
    out[p++] = (c1 << 2) | (c2 >> 4)
    if (cleaned[i + 2] !== '=') out[p++] = ((c2 & 15) << 4) | (c3 >> 2)
    if (cleaned[i + 3] !== '=') out[p++] = ((c3 & 3) << 6) | c4
  }
  return out
}

/** base64url → UTF-8 字符串 */
function base64UrlToString(input: string): string {
  const base64 = input.replace(/-/g, '+').replace(/_/g, '/')
  const bytes = base64Decode(base64)
  // 简易 UTF-8 解码（claims 通常是 ASCII/UTF-8 JSON，emoji 也覆盖）
  let str = ''
  let i = 0
  while (i < bytes.length) {
    const b = bytes[i]
    if (b < 0x80) {
      str += String.fromCharCode(b)
      i++
    } else if (b < 0xe0) {
      str += String.fromCharCode(((b & 0x1f) << 6) | (bytes[i + 1] & 0x3f))
      i += 2
    } else if (b < 0xf0) {
      str += String.fromCharCode(
        ((b & 0x0f) << 12) | ((bytes[i + 1] & 0x3f) << 6) | (bytes[i + 2] & 0x3f),
      )
      i += 3
    } else {
      // 4 字节 UTF-8 → surrogate pair
      const codePoint =
        ((b & 0x07) << 18) |
        ((bytes[i + 1] & 0x3f) << 12) |
        ((bytes[i + 2] & 0x3f) << 6) |
        (bytes[i + 3] & 0x3f)
      const offset = codePoint - 0x10000
      str += String.fromCharCode(0xd800 + (offset >> 10), 0xdc00 + (offset & 0x3ff))
      i += 4
    }
  }
  return str
}

/** 解析 JWT payload（不验签，仅读 claims） */
export function decodeJwt(token: string): JwtClaims | null {
  const parts = token.split('.')
  if (parts.length !== 3) return null
  try {
    return JSON.parse(base64UrlToString(parts[1])) as JwtClaims
  } catch {
    return null
  }
}

/** 是否过期（提前 30s 缓冲） */
export function isTokenExpired(token: string): boolean {
  const claims = decodeJwt(token)
  if (!claims || !claims.exp) return true
  return claims.exp * 1000 - 30_000 < Date.now()
}

export const auth = {
  getAccessToken(): string | null {
    return wx.getStorageSync(STORAGE_KEY_ACCESS) || null
  },

  getRefreshToken(): string | null {
    return wx.getStorageSync(STORAGE_KEY_REFRESH) || null
  },

  getUser(): StoredUser | null {
    return wx.getStorageSync(STORAGE_KEY_USER) || null
  },

  getUserId(): string | null {
    // 优先从 JWT 解析（按 ADR 0005 多租户由 JWT 携带 userId）
    const token = this.getAccessToken()
    if (token) {
      const claims = decodeJwt(token)
      if (claims?.userId) return String(claims.userId)
    }
    const user = this.getUser()
    return user?.id ?? null
  },

  setTokens(access: string, refresh: string, user: StoredUser) {
    wx.setStorageSync(STORAGE_KEY_ACCESS, access)
    wx.setStorageSync(STORAGE_KEY_REFRESH, refresh)
    wx.setStorageSync(STORAGE_KEY_USER, user)
  },

  clear() {
    wx.removeStorageSync(STORAGE_KEY_ACCESS)
    wx.removeStorageSync(STORAGE_KEY_REFRESH)
    wx.removeStorageSync(STORAGE_KEY_USER)
  },

  /** 是否已登录且 token 未过期 */
  isAuthenticated(): boolean {
    const token = this.getAccessToken()
    if (!token) return false
    return !isTokenExpired(token)
  },

  /** 跳登录页（保留当前页路径作为 redirect） */
  redirectToLogin() {
    const pages = getCurrentPages()
    const current = pages[pages.length - 1]
    const currentPath = current ? `/${current.route}` : ''
    wx.reLaunch({ url: `/pages/login/login?redirect=${encodeURIComponent(currentPath)}` })
  },
}
