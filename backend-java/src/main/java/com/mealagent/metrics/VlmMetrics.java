package com.mealagent.metrics;

import io.micrometer.core.instrument.Counter;
import io.micrometer.core.instrument.DistributionSummary;
import io.micrometer.core.instrument.MeterRegistry;
import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Component;

/**
 * VLM 成本指标（按 ADR 0006 §5 关键指标 #2, #3）。
 * <p>
 *   meal_agent_vlm_cost_yuan_total{model="claude-sonnet-4-6|claude-haiku-4-5"}
 *   meal_agent_vlm_calls_per_order（分布）
 * <p>
 * Agent Python 端 vlm/cost.py 通过 HTTP /api/v1/metrics/vlm 推过来。
 */
@Component
@RequiredArgsConstructor
public class VlmMetrics {

    private final MeterRegistry registry;

    /** 累加 VLM 调用成本（按模型分桶） */
    public void addCost(String model, double yuan) {
        Counter.builder("meal_agent_vlm_cost_yuan_total")
                .description("Cumulative VLM cost in CNY")
                .tag("model", model)
                .register(registry)
                .increment(yuan);
    }

    /** 累加 VLM 调用 token 数（input + output） */
    public void addTokens(String model, long inputTokens, long outputTokens) {
        Counter.builder("meal_agent_vlm_tokens_total")
                .description("Cumulative VLM tokens")
                .tag("model", model)
                .tag("direction", "input")
                .register(registry)
                .increment(inputTokens);
        Counter.builder("meal_agent_vlm_tokens_total")
                .description("Cumulative VLM tokens")
                .tag("model", model)
                .tag("direction", "output")
                .register(registry)
                .increment(outputTokens);
    }

    /** 单订单 VLM 调用次数分布 */
    public void recordCallsPerOrder(int calls) {
        DistributionSummary.builder("meal_agent_vlm_calls_per_order")
                .description("VLM calls per order")
                .publishPercentileHistogram()
                .register(registry)
                .record(calls);
    }

    /** 单订单 VLM 成本（红线 2: > ¥0.15 告警） */
    public void recordCostPerOrder(double yuan) {
        DistributionSummary.builder("meal_agent_vlm_cost_per_order_yuan")
                .description("VLM cost per order in CNY")
                .publishPercentileHistogram()
                .register(registry)
                .record(yuan);
    }
}
