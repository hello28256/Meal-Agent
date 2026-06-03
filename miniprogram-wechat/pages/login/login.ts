// pages/login/login.ts
import { auth } from '../../utils/auth'
import { authApi } from '../../utils/api'

interface PageData {
  loading: boolean
  errorMsg: string
  redirect: string
}

Page<PageData>({
  data: {
    loading: false,
    errorMsg: '',
    redirect: '',
  },

  onLoad(options) {
    // 已登录直接跳过
    if (auth.isAuthenticated()) {
      this.handleRedirect()
      return
    }
    // 解析 redirect 参数（从 auth.redirectToLogin 透传）
    this.setData({ redirect: decodeURIComponent(options.redirect || '') })
  },

  async onLogin() {
    this.setData({ loading: true, errorMsg: '' })
    try {
      // 1. 调 wx.login 拿 code
      const code = await this.callWxLogin()
      console.log('[DEBUG] [onLogin] wx.login code:', code.slice(0, 8) + '...')

      // 2. 尝试拿用户信息（getUserProfile 在新版本会弹授权）
      const userInfo = await this.tryGetUserProfile()

      // 3. code → 后端换 JWT
      const result = await authApi.wxLogin(code, userInfo)
      console.log('[DEBUG] [onLogin] 登录成功, userId:', result.user.id)

      // 4. 存 token + user
      auth.setTokens(result.accessToken, result.refreshToken, result.user)
      getApp<IAppOption>().globalData.userId = result.user.id

      wx.showToast({ title: '登录成功', icon: 'success' })
      this.handleRedirect()
    } catch (err) {
      const msg = (err as Error).message || '登录失败'
      console.error('[ERROR] [onLogin] 登录失败:', msg)
      this.setData({ errorMsg: msg })
    } finally {
      this.setData({ loading: false })
    }
  },

  callWxLogin(): Promise<string> {
    return new Promise((resolve, reject) => {
      wx.login({
        success: (res) => (res.code ? resolve(res.code) : reject(new Error('wx.login 无 code'))),
        fail: () => reject(new Error('wx.login 失败')),
      })
    })
  },

  tryGetUserProfile(): Promise<{ nickname: string; avatarUrl: string } | undefined> {
    // getUserProfile 仅在 button open-type="chooseAvatar" 触发时新版本才有效
    // 此处容错处理：拿不到就用空对象，让后端用 unionid 建默认用户
    return new Promise((resolve) => {
      wx.getUserProfile({
        desc: '用于完善用户资料',
        success: (res) =>
          resolve({ nickname: res.userInfo.nickName, avatarUrl: res.userInfo.avatarUrl }),
        fail: () => resolve(undefined),
      })
    })
  },

  handleRedirect() {
    const target = this.data.redirect && this.data.redirect !== '/pages/login/login'
      ? this.data.redirect
      : '/pages/index/index'
    // 用 reLaunch 避免回退到登录页
    wx.reLaunch({ url: target })
  },
})
