import client, { type ApiEnvelope } from './client'

export interface ServiceHealth {
  service: string
  version: string
  status: string
  timestamp: string
}

export async function fetchBackendJavaHealth(): Promise<ServiceHealth> {
  const resp = await client.get<ApiEnvelope<ServiceHealth>>('/api/v1/health')
  return resp.data.data
}
