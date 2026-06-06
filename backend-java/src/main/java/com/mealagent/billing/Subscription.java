package com.mealagent.billing;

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

import java.time.LocalDateTime;

/**
 * 订阅记录 (按 ADR 0006 §3 计费模型)。
 * <p>
 * 一条 subscription = 一次激活/续费, expires_at 是到期时间。
 * 同一 userId 可有多条历史记录 (按 expires_at DESC 找最新)。
 */
@Data
@Builder
@NoArgsConstructor
@AllArgsConstructor
@Entity
@Table(name = "subscription")
public class Subscription {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(name = "user_id", nullable = false)
    private Long userId;

    @Enumerated(EnumType.STRING)
    @Column(name = "plan", nullable = false, length = 16)
    private BillingPlan plan;

    @Column(name = "started_at", nullable = false)
    private LocalDateTime startedAt;

    @Column(name = "expires_at", nullable = false)
    private LocalDateTime expiresAt;

    /** 来源: CARD / PAY / TRIAL */
    @Column(name = "source", nullable = false, length = 16)
    private String source;

    @Column(name = "card_id")
    private Long cardId;

    @Column(name = "pay_order_id")
    private Long payOrderId;

    @Column(name = "created_at", nullable = false)
    private LocalDateTime createdAt;
}
