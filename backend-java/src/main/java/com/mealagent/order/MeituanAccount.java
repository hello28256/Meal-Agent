package com.mealagent.order;

import jakarta.persistence.*;
import lombok.AllArgsConstructor;
import lombok.Builder;
import lombok.Data;
import lombok.NoArgsConstructor;

import java.time.LocalDateTime;

/**
 * 美团账号 (per-user 独占, ADR 0005 §2)。
 * <p>
 * 关键红线:
 *   - cookie_blob 必须 AES-GCM 加密 (红线 5: 不持久化美团密码)
 *   - 一个用户一个美团账号 (per-user 独占, 避免共享设备被风控关联)
 * <p>
 * 加密方式: AES-GCM + HKDF (Master Key + per-user salt → per-user key)
 * 加密实现: 阶段 3.6 (Agent 端 cookie_vault.py), Java 端只在读写时拿到密文 blob, 不解。
 */
@Data
@Builder
@NoArgsConstructor
@AllArgsConstructor
@Entity
@Table(name = "meituan_account",
        indexes = {
                @Index(name = "idx_status_expires", columnList = "status,expires_at")
        })
public class MeituanAccount {

    @Id
    @Column(name = "user_id")
    private Long userId;

    /**
     * AES-GCM 加密后的 cookie 串。
     * 长度上限 2048B, 原始 cookie ~1-2KB, 加密后一般不超过 1.5KB。
     */
    @Lob
    @Column(name = "cookie_blob", nullable = false, columnDefinition = "VARBINARY(2048)")
    private byte[] cookieBlob;

    @Column(name = "expires_at")
    private LocalDateTime expiresAt;

    @Column(name = "last_login_at")
    private LocalDateTime lastLoginAt;

    @Column(name = "last_refresh_at")
    private LocalDateTime lastRefreshAt;

    /** ACTIVE / EXPIRED / INVALID */
    @Column(name = "status", nullable = false, length = 16)
    private String status;

    @Column(name = "created_at", nullable = false, updatable = false)
    private LocalDateTime createdAt;

    @Column(name = "updated_at", nullable = false)
    private LocalDateTime updatedAt;

    @PrePersist
    void onCreate() {
        LocalDateTime now = LocalDateTime.now();
        if (createdAt == null) {
            createdAt = now;
        }
        updatedAt = now;
        if (status == null) {
            status = "ACTIVE";
        }
    }

    @PreUpdate
    void onUpdate() {
        updatedAt = LocalDateTime.now();
    }
}
