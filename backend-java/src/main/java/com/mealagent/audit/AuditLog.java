package com.mealagent.audit;

import jakarta.persistence.Column;
import jakarta.persistence.Entity;
import jakarta.persistence.GeneratedValue;
import jakarta.persistence.GenerationType;
import jakarta.persistence.Id;
import jakarta.persistence.Index;
import jakarta.persistence.Table;
import lombok.AllArgsConstructor;
import lombok.Builder;
import lombok.Data;
import lombok.NoArgsConstructor;
import org.hibernate.annotations.CreationTimestamp;

import java.time.LocalDateTime;

/**
 * 审计日志（按 ADR 0006 §6 合规）。
 * <p>
 * 谁在什么时候访问了哪个 user_id 的敏感数据（cookie / 偏好 / 健康度）。
 * 用途:
 *   - DSL 数据安全法合规（"操作可追溯"）
 *   - 内部安全审计（异常访问检测）
 *   - 用户"我的数据被谁看过"查询
 * <p>
 * 索引: target_user_id（按被访问方查） + actor_id（按访问方查）。
 */
@Data
@Builder
@NoArgsConstructor
@AllArgsConstructor
@Entity
@Table(name = "audit_log",
        indexes = {
                @Index(name = "idx_target", columnList = "target_user_id"),
                @Index(name = "idx_actor", columnList = "actor_id")
        })
public class AuditLog {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    /** 访问者 user_id（管理员 / 用户自己 / JOB） */
    @Column(name = "actor_id", nullable = false)
    private Long actorId;

    /** 动作类型: VIEW_COOKIE / UPDATE_PREF / VIEW_HEALTH / DELETE_USER / EXPORT_DATA */
    @Column(name = "action", nullable = false, length = 64)
    private String action;

    /** 被访问方 user_id（可以为空，比如系统批量操作） */
    @Column(name = "target_user_id")
    private Long targetUserId;

    @Column(name = "ip", length = 64)
    private String ip;

    @Column(name = "user_agent", length = 256)
    private String userAgent;

    @CreationTimestamp
    @Column(name = "created_at", nullable = false, updatable = false)
    private LocalDateTime createdAt;
}
