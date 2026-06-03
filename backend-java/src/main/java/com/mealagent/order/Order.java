package com.mealagent.order;

import jakarta.persistence.*;
import lombok.AllArgsConstructor;
import lombok.Builder;
import lombok.Data;
import lombok.NoArgsConstructor;

import java.math.BigDecimal;
import java.time.LocalDateTime;

/**
 * 订单实体。
 * 状态机见 {@link OrderStateMachine} (ADR 0005 §5)。
 * <p>
 * 关键字段:
 *   user_id — 必带索引, 所有查询必须 WHERE user_id = ? (红线 3 多租户隔离)
 *   items_json — 序列化为 JSON 字符串存 MySQL JSON 列
 *   wx_prepay_id — 微信预支付单, 由 WechatPayController 创建
 *   wx_transaction_id — 微信支付回调后回填, 财务对账用
 */
@Data
@Builder
@NoArgsConstructor
@AllArgsConstructor
@Entity
@Table(name = "order",
        indexes = {
                @Index(name = "idx_user_status", columnList = "user_id,status"),
                @Index(name = "idx_user_created", columnList = "user_id,created_at"),
                @Index(name = "idx_status_expire", columnList = "status,expire_at")
        })
public class Order {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(name = "user_id", nullable = false)
    private Long userId;

    @Column(name = "merchant_id", nullable = false, length = 64)
    private String merchantId;

    @Column(name = "merchant_name", length = 128)
    private String merchantName;

    /** 菜品明细 JSON 字符串, 存 MySQL JSON 列。结构: [{"sku","name","qty","price"}] */
    @Column(name = "items_json", nullable = false, columnDefinition = "JSON")
    private String itemsJson;

    @Column(name = "total_amount", precision = 8, scale = 2)
    private BigDecimal totalAmount;

    @Column(name = "status", nullable = false, length = 16)
    private String status;

    @Column(name = "screenshot_url", length = 256)
    private String screenshotUrl;

    @Column(name = "wx_prepay_id", length = 64)
    private String wxPrepayId;

    @Column(name = "wx_transaction_id", length = 64)
    private String wxTransactionId;

    @Column(name = "expire_at")
    private LocalDateTime expireAt;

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
        // 默认 30 分钟后过期 (ADR 0005 §5)
        if (expireAt == null) {
            expireAt = now.plusMinutes(30);
        }
    }

    @PreUpdate
    void onUpdate() {
        updatedAt = LocalDateTime.now();
    }
}
