package com.mealagent.metrics;

import io.micrometer.core.instrument.Counter;
import io.micrometer.core.instrument.MeterRegistry;
import io.micrometer.core.instrument.Tags;
import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Component;

/**
 * 风控指标（按 ADR 0006 §5 关键指标 - 风险事件）。
 * <p>
 *   meal_agent_risk_events_total{type="captcha|login_fail|ui_changed|..."}
 *   meal_agent_risk_health_transition_total{from,to}
 *   meal_agent_risk_user_health{level="healthy|risky|critical"}
 */
@Component
@RequiredArgsConstructor
public class RiskMetrics {

    private final MeterRegistry registry;

    /** 单事件计数 */
    public void eventCount(Long userId, String type) {
        Counter.builder("meal_agent_risk_events_total")
                .description("Risk events reported by agent")
                .tag("type", type.toLowerCase())
                .register(registry)
                .increment();
    }

    /** 健康度状态转移 */
    public void healthTransition(Long userId, String from, String to) {
        Counter.builder("meal_agent_risk_health_transition_total")
                .description("Account health level transitions")
                .tags(Tags.of("from", from.toLowerCase(), "to", to.toLowerCase()))
                .register(registry)
                .increment();
    }

    /** 调度周期结束时上报全量分布 */
    public void healthSummary(int total, int healthy, int risky, int critical) {
        registry.gauge("meal_agent_risk_user_health",
                Tags.of("level", "healthy"), healthy);
        registry.gauge("meal_agent_risk_user_health",
                Tags.of("level", "risky"), risky);
        registry.gauge("meal_agent_risk_user_health",
                Tags.of("level", "critical"), critical);
        registry.gauge("meal_agent_risk_user_total",
                Tags.empty(), total);
    }
}
