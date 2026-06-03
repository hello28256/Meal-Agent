package com.mealagent.risk;

import com.mealagent.audit.AuditLogService;
import com.mealagent.common.ApiResponse;
import com.mealagent.user.UserContext;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.security.access.prepost.PreAuthorize;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

/**
 * 风控 REST 接口（按 ADR 0006 §4）。
 * <p>
 * POST /api/v1/risk/event        Agent 上报异常事件（仅 JOB 角色可调，或 USER 调自己的）
 * GET  /api/v1/risk/health/{uid} 查询账号健康度（自己可查自己 / ADMIN 可查任意）
 */
@Slf4j
@RestController
@RequestMapping("/api/v1/risk")
@RequiredArgsConstructor
public class RiskController {

    private final AccountHealthService healthService;
    private final AuditLogService auditLogService;

    /** Agent Python 上报异常事件 */
    @PostMapping("/event")
    public ApiResponse<AccountHealth> reportEvent(@RequestBody RiskEventType event) {
        // 红线 3: 多租户隔离 - 非 ADMIN 只能上报自己
        UserContext.PrincipalUser current = UserContext.current();
        if (current == null) {
            return ApiResponse.error(401, "unauthorized");
        }
        if (!"ADMIN".equals(current.getRole()) && !"JOB".equals(current.getRole())) {
            if (!event.getUserId().equals(current.getUserId())) {
                return ApiResponse.error(403, "cannot report event for other user");
            }
        }
        log.info("[DEBUG] Risk event reported: userId={} type={} taskId={}",
                event.getUserId(), event.getType(), event.getTaskId());
        AccountHealth h = healthService.reportEvent(event);
        return ApiResponse.ok(h);
    }

    /** 查询账号健康度 */
    @GetMapping("/health/{userId}")
    @PreAuthorize("@userAuthz.canAccess(#userId)")
    public ApiResponse<AccountHealth> getHealth(@PathVariable Long userId) {
        // 审计: 谁在什么时候查了谁的健康度
        UserContext.PrincipalUser current = UserContext.current();
        auditLogService.log(current != null ? current.getUserId() : 0L,
                "VIEW_HEALTH", userId, null, null);
        return ApiResponse.ok(healthService.getOrInit(userId));
    }
}
