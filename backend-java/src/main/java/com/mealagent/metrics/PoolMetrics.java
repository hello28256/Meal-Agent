package com.mealagent.metrics;

import io.micrometer.core.instrument.MeterRegistry;
import io.micrometer.core.instrument.Tags;
import io.micrometer.core.instrument.Timer;
import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Component;

import java.util.concurrent.TimeUnit;

/**
 * 模拟器池指标（按 ADR 0006 §5 关键指标 #4, #8）。
 * <p>
 *   meal_agent_emulator_slots{state="warm|busy|dead|draining"}
 *   meal_agent_pool_acquire_seconds（直方图）
 * <p>
 * 数据由 Agent Python 端 pool/manager.py 通过 /api/v1/metrics/pool 推送。
 */
@Component
@RequiredArgsConstructor
public class PoolMetrics {

    private final MeterRegistry registry;

    /** 槽位分布（用 Gauge：直接覆盖最近一次上报值） */
    public void setSlotState(String state, int count) {
        registry.gauge("meal_agent_emulator_slots",
                Tags.of("state", state),
                count);
    }

    /** 槽位获取耗时 */
    public void recordAcquire(long nanos) {
        Timer.builder("meal_agent_pool_acquire_seconds")
                .description("Time to acquire an emulator slot")
                .publishPercentileHistogram()
                .register(registry)
                .record(nanos, TimeUnit.NANOSECONDS);
    }

    /** 槽位死亡事件 */
    public void slotDied() {
        registry.counter("meal_agent_pool_slot_dead_total",
                "state", "dead").increment();
    }
}
