// app.ts
import { request } from './utils/request'
import { auth } from './utils/auth'

// 全局类型扩展
declare global {
  interface App {
    globalData: {
      backendBaseUrl: string
      userId: string | null
    }
  }
}

App<IAppOption>({
  globalData: {
    // 开发期走后端代理；生产期填真实 Java 服务域名
    backendBaseUrl: 'http://localhost:8080',
    userId: null,
  },
  onLaunch() {
    console.log('[DEBUG] [onLaunch] 小程序启动, 时间:', new Date().toISOString())
    // 1. 解析 JWT → globalData.userId（按 ADR 0005：多租户由后端按 JWT 解析，前端不传 userId）
    const userId = auth.getUserId()
    this.globalData.userId = userId
    console.log('[DEBUG] [onLaunch] 当前 userId:', userId)

    // 2. 探测后端连通性
    request<{ service: string; status: string }>({
      url: '/api/v1/health',
    })
      .then((data) => console.log('[DEBUG] [onLaunch] 后端连通:', data))
      .catch((err) => console.warn('[WARN] [onLaunch] 后端不可达:', err.message))
  },
})
