package com.mealagent.metrics;

import io.micrometer.core.instrument.Counter;
import io.micrometer.core.instrument.MeterRegistry;
import io.micrometer.core.instrument.Timer;
import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Component;

import java.util.concurrent.TimeUnit;

/**
 * 订单相关指标（按 ADR 0006 §5 关键指标 #1, #2, #9, #10）。
 * <p>
 *   meal_agent_orders_total{status="success|failed|expired|paid"}
 *   meal_agent_pay_callback_seconds（直方图）
 *   meal_agent_orders_paid_total（按天）
 */
@Component
@RequiredArgsConstructor
public class OrderMetrics {

    private final MeterRegistry registry;

    /** 订单终态计数器（success / failed / expired） */
    public void orderFinished(String status) {
        Counter.builder("meal_agent_orders_total")
                .description("Total orders by terminal status")
                .tag("status", status)
                .register(registry)
                .increment();
    }

    /** 支付回调耗时（秒） */
    public void recordPayCallback(long nanos) {
        Timer.builder("meal_agent_pay_callback_seconds")
                .description("WeChat Pay callback processing latency")
                .publishPercentileHistogram()
                .register(registry)
                .record(nanos, TimeUnit.NANOSECONDS);
    }

    /** 支付成功 +1（按天标签，靠 Prometheus 自身的 label 区分） */
    public void orderPaid() {
        Counter.builder("meal_agent_orders_paid_total")
                .description("Total paid orders")
                .register(registry)
                .increment();
    }
}
