package com.mealagent.order;

import org.springframework.data.domain.Page;
import org.springframework.data.domain.Pageable;
import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.data.jpa.repository.Query;
import org.springframework.data.repository.query.Param;
import org.springframework.stereotype.Repository;

import java.time.LocalDateTime;
import java.util.List;
import java.util.Optional;

/**
 * 订单仓库。
 * 所有方法必须带 user_id 过滤 (红线 3 多租户隔离)。
 */
@Repository
public interface OrderRepository extends JpaRepository<Order, Long> {

    /** 按 ID + userId 查 (双条件, 防止越权访问别人的订单) */
    Optional<Order> findByIdAndUserId(Long id, Long userId);

    /** 用户的全部订单 (分页) */
    Page<Order> findByUserIdOrderByCreatedAtDesc(Long userId, Pageable pageable);

    /** 用户某种状态的订单 (用于"我的待付款"等) */
    List<Order> findByUserIdAndStatus(Long userId, String status);

    /**
     * EXPIRED 扫描任务: 找超时未支付订单。
     * 用 idx_status_expire 索引, 5 分钟跑一次 (后续 Schedule 模块接 Quartz)。
     */
    @Query("SELECT o FROM Order o WHERE o.status IN :activeStatuses AND o.expireAt < :now")
    List<Order> findExpiringOrders(@Param("activeStatuses") List<String> activeStatuses,
                                   @Param("now") LocalDateTime now);

    /**
     * 每日失败汇总: 找指定状态集合在时间区间内的订单 (subscription.DailySummaryJob 用)。
     */
    List<Order> findByStatusInAndUpdatedAtBetween(List<String> statuses, LocalDateTime start, LocalDateTime end);
}
