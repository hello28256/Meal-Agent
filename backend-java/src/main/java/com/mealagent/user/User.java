package com.mealagent.user;

import jakarta.persistence.Column;
import jakarta.persistence.Entity;
import jakarta.persistence.EnumType;
import jakarta.persistence.Enumerated;
import jakarta.persistence.GeneratedValue;
import jakarta.persistence.GenerationType;
import jakarta.persistence.Id;
import jakarta.persistence.Table;
import lombok.AllArgsConstructor;
import lombok.Builder;
import lombok.Data;
import lombok.NoArgsConstructor;
import org.hibernate.annotations.CreationTimestamp;
import org.hibernate.annotations.UpdateTimestamp;

import java.time.LocalDateTime;

/**
 * 用户实体（按 ADR 0005 §1）
 * <p>
 *  - unionid 为主键策略的唯一索引（多端打通）
 *  - miniapp_openid / mp_openid / app_openid 三个唯一索引（每端一个 openid）
 *  - id 仍为自增 BIGINT（兼容 JPA）
 *  - role: USER / ADMIN / JOB
 *  - status: ACTIVE / BANNED
 */
@Data
@NoArgsConstructor
@AllArgsConstructor
@Builder
@Entity
@Table(name = "`user`")
public class User {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    /** 微信开放平台 unionid（多端打通） */
    @Column(name = "unionid", unique = true, length = 64)
    private String unionid;

    /** 微信小程序 openid */
    @Column(name = "miniapp_openid", unique = true, length = 64)
    private String miniappOpenid;

    /** 微信公众号 openid（预留） */
    @Column(name = "mp_openid", unique = true, length = 64)
    private String mpOpenid;

    /** 移动 App openid（预留） */
    @Column(name = "app_openid", unique = true, length = 64)
    private String appOpenid;

    @Column(name = "nickname", length = 64)
    private String nickname;

    @Column(name = "avatar_url", length = 256)
    private String avatarUrl;

    @Enumerated(EnumType.STRING)
    @Column(name = "role", nullable = false, length = 16)
    private Role role;

    @Enumerated(EnumType.STRING)
    @Column(name = "status", nullable = false, length = 16)
    private Status status;

    @CreationTimestamp
    @Column(name = "created_at", nullable = false, updatable = false)
    private LocalDateTime createdAt;

    @UpdateTimestamp
    @Column(name = "updated_at", nullable = false)
    private LocalDateTime updatedAt;

    public enum Role { USER, ADMIN, JOB }

    public enum Status { ACTIVE, BANNED }
}
