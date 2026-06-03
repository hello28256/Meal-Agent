package com.mealagent.schedule;

import lombok.RequiredArgsConstructor;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Service;

import java.time.Duration;
import java.util.concurrent.ThreadLocalRandom;

/**
 * 指数退避重试策略 (按 ADR 0005 §3)
 * <pre>
 *   base 60s -> 60s, 300s, 1500s
 *   base 60s * 5^0 / 5^1 / 5^2
 *   max retry = 3
 *   ±20% 抖动避免雪崩
 * </pre>
 * 不做"业务重试" — 真正的重试通过 {@link ScheduleInstance} 状态机 RETRY_WAIT -> RUNNING 推进.
 * 本服务只算"再等多久".
 */
@Service
@RequiredArgsConstructor
public class RetryService {

    @Value("${meal-agent.schedule.retry-base-seconds:60}")
    private long baseSeconds;

    @Value("${meal-agent.schedule.retry-max-count:3}")
    private int maxCount;

    @Value("${meal-agent.schedule.retry-jitter-ratio:0.2}")
    private double jitterRatio;

    /**
     * @return 重试等待时长 (含抖动), retryCount 越界或达到 max 返回 null (不再重试)
     */
    public Duration computeBackoff(int retryCount) {
        if (retryCount < 0 || retryCount >= maxCount) {
            return null;
        }
        // 60 * 5^n 秒
        long backoffSec = (long) (baseSeconds * Math.pow(5, retryCount));
        // ±20% 抖动
        double ratio = 1.0 + (ThreadLocalRandom.current().nextDouble() * 2 - 1) * jitterRatio;
        long jittered = Math.max(1, (long) (backoffSec * ratio));
        return Duration.ofSeconds(jittered);
    }

    public int maxRetries() {
        return maxCount;
    }
}
