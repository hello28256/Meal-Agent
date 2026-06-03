package com.mealagent.security;

import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.redisson.api.RBucket;
import org.redisson.api.RedissonClient;
import org.springframework.stereotype.Component;

import java.time.Duration;
import java.util.Date;

/**
 * Refresh Token 黑名单（按 ADR 0005 §1 - 旋转 / 一次性）
 * <p>
 * key:   jwt:bl:{jti}
 * value: "1"
 * TTL:   剩余有效期（refresh token 30d，撤销时按剩余时间设置）
 */
@Slf4j
@Component
@RequiredArgsConstructor
public class RefreshTokenBlacklist {

    private static final String KEY_PREFIX = "jwt:bl:";

    private final RedissonClient redisson;

    public void revoke(String jti, Date expiration) {
        if (jti == null) return;
        long ttlMs = expiration.getTime() - System.currentTimeMillis();
        if (ttlMs <= 0) {
            log.debug("[DEBUG] refresh jti 已过期，无需撤销: jti={}", jti);
            return;
        }
        RBucket<String> bucket = redisson.getBucket(KEY_PREFIX + jti);
        bucket.set("1", Duration.ofMillis(ttlMs));
        log.info("[DEBUG] refresh token 撤销: jti={}, ttlMs={}", jti, ttlMs);
    }

    public boolean isRevoked(String jti) {
        if (jti == null) return false;
        return redisson.getBucket(KEY_PREFIX + jti).isExists();
    }
}
