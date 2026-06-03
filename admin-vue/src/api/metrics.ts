/**
 * 监控 / 指标 API (按 ADR 0006 §5 Prometheus + Grafana)
 * - 摘要: 关键指标 (订单成功率 / VLM 成本 / 模拟器槽位 / 套餐分布)
 * - 原始: 直通 Spring Boot Actuator /actuator/prometheus (文本)
 * - 仪表盘: Grafana iframe 嵌入 URL
 */
import axios from 'axios'

// Actuator 直连 (不走 ApiEnvelope 壳)
const actuatorClient = axios.create({
  baseURL: import.meta.env.VITE_BACKEND_JAVA_URL,
  timeout: 10000,
})

// 复用主 client 的 JWT 注入
actuatorClient.interceptors.request.use((config) => {
  const raw = localStorage.getItem('meal-agent-admin-auth')
  if (raw) {
    try {
      const snap = JSON.parse(raw) as { accessToken?: string }
      if (snap.accessToken) {
        config.headers = config.headers ?? {}
        config.headers['Authorization'] = `Bearer ${snap.accessToken}`
      }
    } catch {
      /* ignore */
    }
  }
  return config
})

export interface MetricsSummary {
  orderSuccessRate: number
  orderTotalToday: number
  vlmCostTodayYuan: number
  vlmCallsPerOrder: number
  emulatorSlots: { total: number; byState: Record<string, number> }
  activeUsers: number
  planDistribution: Record<string, number>
  payCallbackP99Ms?: number
  updatedAt: string
}

export async function fetchMetricsSummary(): Promise<MetricsSummary> {
  const resp = await actuatorClient.get<MetricsSummary>('/api/v1/admin/metrics/summary')
  return resp.data
}

/** 拉取 Prometheus 原始文本 (供前端展示或调试) */
export async function fetchPrometheusText(): Promise<string> {
  const resp = await actuatorClient.get<string>('/actuator/prometheus', {
    responseType: 'text',
    transformResponse: [(d) => d],
  })
  return resp.data
}

/** Grafana 仪表盘 iframe 嵌入 URL (由环境变量配置) */
export function grafanaDashboardUrl(): string {
  return import.meta.env.VITE_GRAFANA_DASHBOARD_URL ?? ''
}
