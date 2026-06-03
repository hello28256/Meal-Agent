package com.mealagent.schedule;

import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;

import java.time.Duration;
import java.util.HashSet;
import java.util.Set;

import static org.junit.jupiter.api.Assertions.assertAll;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * 指数退避重试策略测试（按 ADR 0005 §3）
 * <pre>
 *   base 60s * 5^n:  60s, 300s, 1500s
 *   max retry = 3 (retryCount >= 3 -> null)
 *   ±20% 抖动
 * </pre>
 */
class RetryServiceTest {

    private static final long BASE = 60L;
    private static final int MAX = 3;
    private static final double JITTER = 0.2;
    private static final long[] EXPECTED_BASE = {60L, 300L, 1500L};

    private RetryService newService() {
        RetryService svc = new RetryService();
        ReflectionTestUtils.setField(svc, "baseSeconds", BASE);
        ReflectionTestUtils.setField(svc, "maxCount", MAX);
        ReflectionTestUtils.setField(svc, "jitterRatio", JITTER);
        return svc;
    }

    @Test
    @DisplayName("retryCount=0/1/2 -> 60s/300s/1500s (含抖动)")
    void backoffGrowsExponentially() {
        RetryService svc = newService();
        for (int n = 0; n < MAX; n++) {
            Duration d = svc.computeBackoff(n);
            assertNotNull(d, "retryCount=" + n + " 应返回非 null");
            long actual = d.getSeconds();
            long expected = EXPECTED_BASE[n];
            long min = (long) (expected * (1.0 - JITTER));
            long max = (long) Math.ceil(expected * (1.0 + JITTER));
            assertTrue(actual >= min && actual <= max,
                    "retryCount=" + n + ": 期望 [" + min + "," + max + "] 实际 " + actual);
        }
    }

    @Test
    @DisplayName("retryCount >= max -> null (不再重试)")
    void returnNullWhenExhausted() {
        RetryService svc = newService();
        for (int n = MAX; n <= MAX + 5; n++) {
            assertNull(svc.computeBackoff(n), "retryCount=" + n + " 应为 null");
        }
    }

    @Test
    @DisplayName("retryCount < 0 -> null (非法输入)")
    void negativeRetryReturnsNull() {
        RetryService svc = newService();
        for (int n : new int[]{-1, -100, Integer.MIN_VALUE}) {
            assertNull(svc.computeBackoff(n), "retryCount=" + n + " 应为 null");
        }
    }

    @Test
    @DisplayName("多次调用结果在范围内, 且具有随机性 (不恒定)")
    void jitterProducesVariance() {
        RetryService svc = newService();
        Set<Long> seen = new HashSet<>();
        for (int i = 0; i < 200; i++) {
            Duration d = svc.computeBackoff(1);
            assertNotNull(d);
            seen.add(d.getSeconds());
        }
        // 200 次抽样, 至少出现 3 个不同秒数 (200 区间内随机值域很宽)
        assertTrue(seen.size() >= 3, "应有随机性, 实际出现 " + seen.size() + " 个不同值: " + seen);
    }

    @Test
    @DisplayName("返回值至少 1 秒 (避免 0s 抖动地板)")
    void minimumOneSecond() {
        // 用极小 base 模拟极端抖动把 0 拉到 0.x 的情形
        RetryService svc = new RetryService();
        ReflectionTestUtils.setField(svc, "baseSeconds", 1L);
        ReflectionTestUtils.setField(svc, "maxCount", 3);
        ReflectionTestUtils.setField(svc, "jitterRatio", 0.2);

        for (int i = 0; i < 100; i++) {
            Duration d = svc.computeBackoff(0);
            assertNotNull(d);
            assertTrue(d.getSeconds() >= 1, "最低 1s, 实际 " + d.getSeconds());
        }
    }

    @Test
    @DisplayName("jitterRatio=0 时结果恒等于 60*5^n")
    void zeroJitterIsDeterministic() {
        RetryService svc = new RetryService();
        ReflectionTestUtils.setField(svc, "baseSeconds", BASE);
        ReflectionTestUtils.setField(svc, "maxCount", MAX);
        ReflectionTestUtils.setField(svc, "jitterRatio", 0.0);

        assertAll(
                () -> assertEquals(60L, svc.computeBackoff(0).getSeconds()),
                () -> assertEquals(300L, svc.computeBackoff(1).getSeconds()),
                () -> assertEquals(1500L, svc.computeBackoff(2).getSeconds())
        );
    }

    @Test
    @DisplayName("maxRetries 暴露配置值")
    void maxRetriesGetter() {
        RetryService svc = newService();
        assertEquals(MAX, svc.maxRetries());
    }

    @Test
    @DisplayName("±20% 抖动边界 - 大量样本全部落在 [base*0.8, base*1.2] 区间内")
    void jitterStaysWithinBounds() {
        RetryService svc = newService();
        for (int n = 0; n < MAX; n++) {
            long expected = EXPECTED_BASE[n];
            long min = (long) (expected * (1.0 - JITTER));
            long max = (long) Math.ceil(expected * (1.0 + JITTER));
            for (int i = 0; i < 500; i++) {
                long actual = svc.computeBackoff(n).getSeconds();
                assertTrue(actual >= min && actual <= max,
                        "retryCount=" + n + " 第 " + i + " 次: 期望 ["
                                + min + "," + max + "] 实际 " + actual);
            }
        }
    }
}
