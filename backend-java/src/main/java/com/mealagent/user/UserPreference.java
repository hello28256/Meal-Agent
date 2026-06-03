package com.mealagent.user;

import jakarta.persistence.Column;
import jakarta.persistence.Entity;
import jakarta.persistence.Id;
import jakarta.persistence.Table;
import lombok.AllArgsConstructor;
import lombok.Builder;
import lombok.Data;
import lombok.NoArgsConstructor;
import org.hibernate.annotations.JdbcTypeCode;
import org.hibernate.annotations.UpdateTimestamp;
import org.hibernate.type.SqlTypes;

import java.math.BigDecimal;
import java.time.LocalDateTime;
import java.util.List;

/**
 * 用户偏好（按 ADR 0005 §7 - user_preference）
 * <p>
 *  - budget_max：单订单金额上限（¥）
 *  - taste_tags：口味标签 JSON 列表（如 ["辣", "清淡"]）
 *  - avoid_merchants：不吃的店 merchant_id JSON 列表
 *  - delivery_addr：默认配送地址
 */
@Data
@NoArgsConstructor
@AllArgsConstructor
@Builder
@Entity
@Table(name = "user_preference")
public class UserPreference {

    /** user_id 主键（与 user.id 一一对应） */
    @Id
    @Column(name = "user_id")
    private Long userId;

    @Column(name = "budget_max", precision = 8, scale = 2)
    private BigDecimal budgetMax;

    @JdbcTypeCode(SqlTypes.JSON)
    @Column(name = "taste_tags", columnDefinition = "json")
    private List<String> tasteTags;

    @JdbcTypeCode(SqlTypes.JSON)
    @Column(name = "avoid_merchants", columnDefinition = "json")
    private List<String> avoidMerchants;

    @Column(name = "delivery_addr", length = 256)
    private String deliveryAddr;

    @UpdateTimestamp
    @Column(name = "updated_at", nullable = false)
    private LocalDateTime updatedAt;
}
