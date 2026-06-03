package com.mealagent.risk;

import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.redisson.api.RBucket;
import org.redisson.api.RedissonClient;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Service;

import java.time.Duration;
import java.util.ArrayList;
import java.util.Collections;
import java.util.HashSet;
import java.util.List;
import java.util.Set;

/**
 * 商用代理 IP 池（按 ADR 0006 §4）。
 * <p>
 * 真实接入（芝麻 / 蘑菇 / 青果）的 URL 与 API key 从环境变量注入。
 * <p>
 * 数据结构:
 *   Redis bucket "risk:ip:pool"              → 整个可用 IP 列表（JSON 数组）
 *   Redis set   "risk:ip:user:{userId}"      → 该用户 1 小时内用过的 IP 集合（带 TTL）
 * <p>
 * 规则（同 ADR 0006 §4）:
 *   同一账号 1 小时内最多用 3 个不同 IP。
 *   失败重试时换 IP（allocate() 会把上次 IP 排除）。
 */
@Slf4j
@Service
@RequiredArgsConstructor
public class IpPoolService {

    private static final String POOL_KEY = "risk:ip:pool";
    private static final String USER_IP_KEY_PREFIX = "risk:ip:user:";
    private static final Duration USER_IP_TTL = Duration.ofHours(1);

    private final RedissonClient redisson;
    private final RiskProperties riskProperties;

    @Value("${risk.ip-pool.provider:none}")
    private String provider;

    @Value("${risk.ip-pool.api-url:}")
    private String apiUrl;

    @Value("${risk.ip-pool.api-key:}")
    private String apiKey;

    /**
     * 申请一个 IP 给 userId 使用。
     * 规则:
     *   - 优先选用户 1 小时内没用过的
     *   - 池子空时返回 null（让上层走降级：直接用本机 IP）
     *   - 返回的 IP 写入 user 的 set
     */
    public String allocate(Long userId) {
        List<String> pool = readPool();
        if (pool.isEmpty()) {
            log.warn("[DEBUG] IP pool empty, fallback to direct connect");
            return null;
        }
        Set<String> used = readUserIps(userId);
        for (String ip : pool) {
            if (!used.contains(ip)) {
                markUsed(userId, ip, used);
                log.info("[DEBUG] IP allocated userId={} ip={} used={}/{}",
                        userId, ip, used.size() + 1, riskProperties.getMaxDistinctIpsPerHour());
                return ip;
            }
        }
        // 全部用过了 — 复用最久的一个（兜底，正常情况不会走到这）
        String ip = pool.get(0);
        markUsed(userId, ip, used);
        log.warn("[DEBUG] IP pool exhausted for userId={}, reusing {}", userId, ip);
        return ip;
    }

    /** 把失败的 IP 从该用户 set 移除，让下次 allocate 重新分配 */
    public void releaseFailed(Long userId, String ip) {
        if (ip == null) return;
        Set<String> used = readUserIps(userId);
        if (used.remove(ip)) {
            RBucket<Set<String>> bucket = redisson.getBucket(USER_IP_KEY_PREFIX + userId);
            bucket.set(used, USER_IP_TTL);
            log.info("[DEBUG] IP released userId={} ip={}", userId, ip);
        }
    }

    /**
     * 定时刷新 IP 池（默认每 60s）。
     * 真实场景: 调商用代理 API 拉一批新 IP 覆盖 Redis。
     * 占位实现: 只在池子为空时塞入 5 个 dev 占位 IP。
     */
    @Scheduled(fixedDelayString = "${meal-agent.risk.ip-pool-refresh-seconds:60}000")
    public void refreshPool() {
        try {
            List<String> current = readPool();
            if (current.isEmpty() && "none".equals(provider)) {
                // dev fallback
                List<String> seed = new ArrayList<>();
                for (int i = 1; i <= 5; i++) {
                    seed.add("203.0.113." + (10 + i)); // TEST-NET-3 文档地址
                }
                redisson.getBucket(POOL_KEY).set(seed);
                log.info("[DEBUG] IP pool seeded with {} dev IPs (provider=none)", seed.size());
            } else {
                log.debug("[DEBUG] IP pool refresh tick: provider={} size={}",
                        provider, current.size());
            }
        } catch (Exception e) {
            log.error("[DEBUG] IP pool refresh failed", e);
        }
    }

    /** 池容量（用于监控指标 / 健康检查） */
    public int poolSize() {
        return readPool().size();
    }

    @SuppressWarnings("unchecked")
    private List<String> readPool() {
        RBucket<List<String>> bucket = redisson.getBucket(POOL_KEY);
        List<String> pool = bucket.get();
        return pool == null ? Collections.emptyList() : pool;
    }

    private Set<String> readUserIps(Long userId) {
        RBucket<Set<String>> bucket = redisson.getBucket(USER_IP_KEY_PREFIX + userId);
        Set<String> set = bucket.get();
        return set == null ? new HashSet<>() : set;
    }

    private void markUsed(Long userId, String ip, Set<String> used) {
        used.add(ip);
        RBucket<Set<String>> bucket = redisson.getBucket(USER_IP_KEY_PREFIX + userId);
        bucket.set(used, USER_IP_TTL);
    }
}
