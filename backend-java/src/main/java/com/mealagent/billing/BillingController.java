package com.mealagent.billing;

import com.mealagent.common.ApiResponse;
import com.mealagent.user.UserContext;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.security.access.prepost.PreAuthorize;
import org.springframework.web.bind.annotation.*;

import java.time.LocalDateTime;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

/**
 * 计费 API (按 ADR 0006 §3)。
 * <p>
 *   - GET  /api/v1/billing/me          当前用户的套餐 + 订阅信息
 *   - POST /api/v1/billing/redeem      卡密兑换
 *   - GET  /api/v1/billing/plans       所有套餐 (公开, 不需登录)
 * <p>
 * ADMIN:
 *   - POST /api/v1/billing/admin/codes  生成卡密 (后续接入 admin-vue)
 */
@Slf4j
@RestController
@RequestMapping("/api/v1/billing")
@RequiredArgsConstructor
public class BillingController {

    private final BillingService billingService;
    private final RedeemCodeService redeemCodeService;
    private final PlanLimitService planLimitService;

    @GetMapping("/me")
    @PreAuthorize("isAuthenticated()")
    public ApiResponse<Map<String, Object>> me() {
        Long uid = UserContext.currentUserId();
        BillingPlan plan = planLimitService.getCurrentPlan(uid);
        Subscription sub = billingService.getCurrent(uid).orElse(null);

        Map<String, Object> data = new HashMap<>();
        data.put("plan", plan.name());
        data.put("dailyOrderLimit", plan.getDailyOrderLimit());
        data.put("unlimited", plan.getDailyOrderLimit() == Integer.MAX_VALUE);
        if (sub != null) {
            Map<String, Object> subDto = new HashMap<>();
            subDto.put("plan", sub.getPlan().name());
            subDto.put("startedAt", sub.getStartedAt());
            subDto.put("expiresAt", sub.getExpiresAt());
            subDto.put("source", sub.getSource());
            data.put("subscription", subDto);
        }
        return ApiResponse.ok(data);
    }

    @PostMapping("/redeem")
    @PreAuthorize("isAuthenticated()")
    public ApiResponse<Map<String, Object>> redeem(@RequestBody RedeemRequest req) {
        Long uid = UserContext.currentUserId();
        if (req == null || req.code() == null || req.code().isBlank()) {
            return ApiResponse.error(400, "卡密不能为空");
        }
        try {
            Subscription sub = billingService.activateRedeemCode(uid, req.code().trim().toUpperCase());
            Map<String, Object> data = new HashMap<>();
            data.put("plan", sub.getPlan().name());
            data.put("expiresAt", sub.getExpiresAt());
            return ApiResponse.ok(data);
        } catch (BillingService.RedeemCodeException e) {
            return ApiResponse.error(400, e.getMessage());
        }
    }

    @GetMapping("/plans")
    public ApiResponse<List<Map<String, Object>>> plans() {
        List<Map<String, Object>> all = new java.util.ArrayList<>();
        for (BillingPlan p : BillingPlan.values()) {
            Map<String, Object> dto = new HashMap<>();
            dto.put("name", p.name());
            dto.put("priceFen", p.getPriceFen());
            dto.put("dailyOrderLimit", p.getDailyOrderLimit());
            dto.put("unlimited", p.getDailyOrderLimit() == Integer.MAX_VALUE);
            dto.put("periodDays", p.getPeriodDays());
            all.add(dto);
        }
        return ApiResponse.ok(all);
    }

    // 内部 / 管理员用 — 阶段 4.9.2 admin-vue 接入
    @PostMapping("/admin/codes")
    @PreAuthorize("hasRole('ADMIN')")
    public ApiResponse<List<String>> generateCodes(@RequestBody GenerateCodesRequest req) {
        BillingPlan plan = BillingPlan.fromString(req.plan());
        List<String> codes = redeemCodeService.generateCodes(plan, req.durationDays(), req.count());
        return ApiResponse.ok(codes);
    }

    public record RedeemRequest(String code) {}
    public record GenerateCodesRequest(String plan, int durationDays, int count) {}
}
