package com.mealagent.pool;

import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.stereotype.Service;

import java.time.Duration;

/**
 * 槽位分配/释放/心跳 — 业务封装层。
 * <p>
 * 状态机 (ADR 0005 §2): WARM → ASSIGNED → BUSY → DRAINING → DEAD
 * <p>
 * 关键约束 (红线 6: 用户级串行): 一个用户同一时刻只能占用一个槽位。
 * 这里用 Redis SETNX 做分布式锁, 锁 key = pool:user:&lt;userId&gt;。
 */
@Slf4j
@Service
@RequiredArgsConstructor
public class PoolSlotService {

    private static final Duration SLOT_LOCK_TTL = Duration.ofMinutes(10);
    private static final Duration HEARTBEAT_INTERVAL = Duration.ofSeconds(5);

    private final PoolClientHttp poolClient;
    private final StringRedisTemplate redis;

    /**
     * 为用户申请槽位。
     * 用户级串行: 先抢 pool:user:&lt;userId&gt; 锁, 抢到再向 Pool 端申请真实槽位。
     * @return slotId, 失败返回 null
     */
    public String acquireForUser(Long userId, String taskType) {
        String userLockKey = userLockKey(userId);
        Boolean locked = redis.opsForValue().setIfAbsent(userLockKey, "1", SLOT_LOCK_TTL);
        if (!Boolean.TRUE.equals(locked)) {
            log.info("[POOL] user-level lock held, skip acquire userId={}", userId);
            return null;
        }
        String slotId = poolClient.acquireSlot(userId, taskType);
        if (slotId == null) {
            redis.delete(userLockKey);
            return null;
        }
        // 记录 slotId 与 userId 的反向映射 (slot_dead 回调时定位 user)
        redis.opsForValue().set(slotKey(slotId), userId.toString(), SLOT_LOCK_TTL);
        return slotId;
    }

    /** 释放槽位 (任务结束 / 失败 / 取消) */
    public void release(String slotId) {
        if (slotId == null) {
            return;
        }
        try {
            poolClient.releaseSlot(slotId);
        } finally {
            String userIdStr = redis.opsForValue().get(slotKey(slotId));
            redis.delete(slotKey(slotId));
            if (userIdStr != null) {
                redis.delete(userLockKey(Long.valueOf(userIdStr)));
            }
        }
    }

    /**
     * 心跳 (Agent 端定时调用, 由调度系统接入)。
     * 槽位进入 DEAD 时返回 true, 业务侧应触发失败转移 (订单 FAILED + 重试)。
     */
    public boolean heartbeat(String slotId) {
        PoolClientHttp.HeartbeatResult result = poolClient.heartbeat(slotId);
        if (result.isDead()) {
            log.warn("[POOL] slot dead slotId={}", slotId);
            // 清理本地映射
            String userIdStr = redis.opsForValue().get(slotKey(slotId));
            redis.delete(slotKey(slotId));
            if (userIdStr != null) {
                redis.delete(userLockKey(Long.valueOf(userIdStr)));
            }
            return true;
        }
        return false;
    }

    /** 槽位 → 用户的反向映射 key */
    private String slotKey(String slotId) {
        return "pool:slot:" + slotId;
    }

    /** 用户级串行锁 key (红线 6) */
    private String userLockKey(Long userId) {
        return "pool:user:" + userId;
    }
}
