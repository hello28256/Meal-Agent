package com.mealagent.risk;

import jakarta.persistence.Column;
import jakarta.persistence.Entity;
import jakarta.persistence.EnumType;
import jakarta.persistence.Enumerated;
import jakarta.persistence.Id;
import jakarta.persistence.Table;
import lombok.AllArgsConstructor;
import lombok.Builder;
import lombok.Data;
import lombok.NoArgsConstructor;
import org.hibernate.annotations.UpdateTimestamp;

import java.time.LocalDateTime;

/**
 * 美团账号健康度（按 ADR 0006 §4）。
 * <p>
 * 主键 = user_id（一对一）。
 * 输入指标（7 天滚动窗口）:
 *   - anomaly_7d: 异常事件次数（验证码 / 登录态失效 / UI 改版 / Toast 错误）
 *   - captcha_7d: 验证码出现次数
 *   - login_fail_7d: 登录失败次数
 *   - cart_success_7d: 加购成功次数（分母）
 * 输出: HEALTHY / RISKY / CRITICAL
 * <p>
 * 阈值（由 application.yml 注入）:
 *   anomaly_7d > 3   → RISKY
 *   anomaly_7d > 5   → CRITICAL
 * <p>
 * cooldown_until: 由 DegradationService 写入，期限内不接新任务。
 */
@Data
@Builder
@NoArgsConstructor
@AllArgsConstructor
@Entity
@Table(name = "account_health")
public class AccountHealth {

    @Id
    @Column(name = "user_id")
    private Long userId;

    @Enumerated(EnumType.STRING)
    @Column(name = "health", nullable = false, length = 16)
    private Health health;

    @Column(name = "anomaly_7d", nullable = false)
    private Integer anomaly7d;

    @Column(name = "captcha_7d", nullable = false)
    private Integer captcha7d;

    @Column(name = "login_fail_7d", nullable = false)
    private Integer loginFail7d;

    @Column(name = "cart_success_7d", nullable = false)
    private Integer cartSuccess7d;

    @Column(name = "cooldown_until")
    private LocalDateTime cooldownUntil;

    @UpdateTimestamp
    @Column(name = "updated_at", nullable = false)
    private LocalDateTime updatedAt;

    public enum Health { HEALTHY, RISKY, CRITICAL }

    /** 初始态: 全部 0 分，HEALTHY。 */
    public static AccountHealth init(Long userId) {
        return AccountHealth.builder()
                .userId(userId)
                .health(Health.HEALTHY)
                .anomaly7d(0)
                .captcha7d(0)
                .loginFail7d(0)
                .cartSuccess7d(0)
                .build();
    }
}
