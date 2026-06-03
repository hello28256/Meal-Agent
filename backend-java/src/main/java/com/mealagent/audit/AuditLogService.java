package com.mealagent.audit;

import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import jakarta.servlet.http.HttpServletRequest;
import org.springframework.web.context.request.RequestContextHolder;
import org.springframework.web.context.request.ServletRequestAttributes;

/**
 * 审计日志写入服务（按 ADR 0006 §6）。
 * <p>
 * 调用点（典型）:
 *   - RiskController.getHealth   → VIEW_HEALTH
 *   - UserController 后续接入     → VIEW_PREF / UPDATE_PREF
 *   - OrderController             → VIEW_ORDER
 *   - 定时任务（账号删除）        → DELETE_USER
 * <p>
 * 失败不抛: 审计失败不该影响业务。写日志用 try/catch 包住。
 */
@Slf4j
@Service
@RequiredArgsConstructor
public class AuditLogService {

    private final AuditLogRepository repository;

    /** 写入一条审计日志（自动尝试从 RequestContextHolder 拿 IP / UA） */
    @Transactional
    public void log(Long actorId, String action, Long targetUserId,
                    String ip, String userAgent) {
        try {
            if (ip == null || userAgent == null) {
                ServletRequestAttributes attrs = (ServletRequestAttributes)
                        RequestContextHolder.getRequestAttributes();
                if (attrs != null) {
                    HttpServletRequest req = attrs.getRequest();
                    if (ip == null) ip = extractIp(req);
                    if (userAgent == null) userAgent = req.getHeader("User-Agent");
                }
            }
            AuditLog entry = AuditLog.builder()
                    .actorId(actorId)
                    .action(action)
                    .targetUserId(targetUserId)
                    .ip(truncate(ip, 64))
                    .userAgent(truncate(userAgent, 256))
                    .build();
            repository.save(entry);
            log.debug("[DEBUG] AuditLog actor={} action={} target={}",
                    actorId, action, targetUserId);
        } catch (Exception e) {
            // 审计失败不能影响主链路
            log.error("[DEBUG] AuditLog write failed: actor={} action={} target={}",
                    actorId, action, targetUserId, e);
        }
    }

    /** 短写重载 */
    public void log(Long actorId, String action, Long targetUserId) {
        log(actorId, action, targetUserId, null, null);
    }

    private String extractIp(HttpServletRequest req) {
        String xff = req.getHeader("X-Forwarded-For");
        if (xff != null && !xff.isBlank()) {
            // 取第一个 IP（最原始客户端）
            return xff.split(",")[0].trim();
        }
        return req.getRemoteAddr();
    }

    private String truncate(String s, int max) {
        if (s == null) return null;
        return s.length() > max ? s.substring(0, max) : s;
    }
}
