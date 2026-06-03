package com.mealagent.metrics;

import io.micrometer.core.instrument.MeterRegistry;
import io.micrometer.core.instrument.Tags;
import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Component;

/**
 * 用户活跃度 / 套餐分布（按 ADR 0006 §5 关键指标 #5）。
 * <p>
 *   meal_agent_user_active{role="user|admin"}
 *   meal_agent_user_subscription{plan="FREE|PRO|TEAM"}
 * <p>
 * 由 BillingService 在订阅状态变更时调 setSubscriptionCount()。
 * DAU 由 scheduled job 每小时统计一次后调 setActiveCount()。
 */
@Component
@RequiredArgsConstructor
public class UserMetrics {

    private final MeterRegistry registry;

    public void setActiveCount(String role, int count) {
        registry.gauge("meal_agent_user_active",
                Tags.of("role", role.toLowerCase()),
                count);
    }

    public void setSubscriptionCount(String plan, int count) {
        registry.gauge("meal_agent_user_subscription",
                Tags.of("plan", plan),
                count);
    }
}
