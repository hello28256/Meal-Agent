package com.mealagent.schedule;

import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.redisson.api.RLock;
import org.redisson.api.RedissonClient;
import org.springframework.stereotype.Service;

import java.util.concurrent.TimeUnit;
import java.util.function.Supplier;

/**
 * 用户级串行锁 (按 ADR 0005 §3 + 架构红线 6)
 * <p>
 * Redisson 分布式锁保证: 同一用户的 Quartz Job + RabbitMQ Consumer 不会并发
 * 操控同一个美团账号 (否则必封号).
 * <p>
 * 调用方在 QuartzJobBean 内 tryLock, 抢不到就放弃本次触发 (不阻塞).
 */
@Slf4j
@Service
@RequiredArgsConstructor
public class UserLockService {

    private static final String LOCK_KEY_PREFIX = "lock:user:";

    private final RedissonClient redisson;

    /**
     * 尝试在指定毫秒内拿锁, 拿到则执行 supplier, 释放锁.
     * <p>
     * 返回 supplier 结果; 拿不到锁返回 null.
     */
    public <T> T tryWithLock(long userId, long waitMs, long leaseMs, Supplier<T> action) {
        String key = LOCK_KEY_PREFIX + userId;
        RLock lock = redisson.getLock(key);
        boolean acquired = false;
        try {
            acquired = lock.tryLock(waitMs, leaseMs, TimeUnit.MILLISECONDS);
            if (!acquired) {
                log.warn("[USER-LOCK] acquire failed, skip. userId={}", userId);
                return null;
            }
            return action.get();
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            log.warn("[USER-LOCK] interrupted userId={}", userId);
            return null;
        } finally {
            if (acquired && lock.isHeldByCurrentThread()) {
                try {
                    lock.unlock();
                } catch (Exception e) {
                    // Redisson 自动续期/释放失败一般不致命, log 后由 leaseMs 兜底
                    log.error("[USER-LOCK] unlock error userId={}", userId, e);
                }
            }
        }
    }

    /** 简单版本: wait 0, lease 60s, runnable */
    public void runWithLock(long userId, Runnable action) {
        tryWithLock(userId, 0, 60_000, () -> {
            action.run();
            return null;
        });
    }
}
