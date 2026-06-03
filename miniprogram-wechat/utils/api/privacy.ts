/** 隐私 / 账号 API（按 ADR 0006 §6 PIPL 撤回同意权） */
import { request } from '../request'

/**
 * 申请删除账号。
 * 后端按 PIPL 处理: 软删 user + 清 Redis 缓存 + 清 MinIO 截图 + 审计留痕。
 * 不可逆操作, 前端必须二次确认 (wx.showModal)。
 */
export function requestAccountDeletion(reason?: string): Promise<{ scheduledAt: string }> {
  return request<{ scheduledAt: string }>({
    url: '/api/v1/privacy/delete-account',
    method: 'POST',
    data: reason ? { reason } : undefined,
  })
}
