package com.mealagent.billing;

import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.util.Optional;

/**
 * 套餐限制查询服务 (按 ADR 0006 §3)。
 * <p>
 * 供调度系统 (ScheduleService / UserLockService) 查询:
 *   - 当前用户什么套餐
 *   - 每天单数上限多少
 *   - 优先级 (用于风控资源竞争)
 * <p>
 * 套餐降级: 套餐查询走 {@code expires_at > now}, 过期自然返回 FREE。
 */
@Service
@RequiredArgsConstructor
public class PlanLimitService {

    private final BillingService billingService;

    /**
     * 取当前生效订阅; 找不到或已过期 → 返回 null (调用方用 getCurrentPlan 兜底成 FREE)。
     */
    @Transactional(readOnly = true)
    public Optional<Subscription> getCurrentSubscription(Long userId) {
        return billingService.getCurrent(userId);
    }

    /**
     * 取当前套餐 (有则返回, 无/过期 → FREE)。
     */
    @Transactional(readOnly = true)
    public BillingPlan getCurrentPlan(Long userId) {
        return billingService.getCurrent(userId)
                .map(Subscription::getPlan)
                .orElse(BillingPlan.FREE);
    }

    /**
     * 取每天单数上限 (Integer.MAX_VALUE 表示无限)。
     */
    @Transactional(readOnly = true)
    public int getDailyOrderLimit(Long userId) {
        return getCurrentPlan(userId).getDailyOrderLimit();
    }

    /**
     * 是否可下单 (供调度系统 / 加购前检查)。
     * 真实实现: 配合 todayOrderCount(userId) > limit 才 false。
     * 这里只返回 "套餐是否限流", 计数由调度系统按日期扫。
     */
    @Transactional(readOnly = true)
    public boolean isLimited(Long userId) {
        return getDailyOrderLimit(userId) != Integer.MAX_VALUE;
    }
}
