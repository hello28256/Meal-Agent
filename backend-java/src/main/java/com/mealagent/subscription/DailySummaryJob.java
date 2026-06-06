package com.mealagent.subscription;

import com.mealagent.billing.PlanLimitService;
import com.mealagent.billing.Subscription;
import com.mealagent.order.Order;
import com.mealagent.order.OrderRepository;
import com.mealagent.order.OrderStateMachine;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;

import java.time.LocalDate;
import java.time.LocalDateTime;
import java.time.ZoneId;
import java.util.List;
import java.util.Map;
import java.util.stream.Collectors;

/**
 * 每日失败汇总任务 (按 ADR 0006 §2)。
 * <p>
 * - cron: 0 0 19 * * ? (每天 19:00, Asia/Shanghai)
 * - ShedLock 已在 ScheduleConfig 启用, 集群只一个节点跑
 * - 行为:
 *   1. 扫描今天所有状态机非 SUCCESS 终态的订单 (FAILED / EXPIRED)
 *   2. 按 userId 分组
 *   3. 调 SubscriptionService.pushDailyFailureSummary 推订阅消息
 * <p>
 * 红线 1: 只"唤起"推送, 不代扣 / 不自动重试
 */
@Slf4j
@Component
@RequiredArgsConstructor
public class DailySummaryJob {

    private final OrderRepository orderRepository;
    private final SubscriptionService subscriptionService;
    private final PlanLimitService planLimitService;

    @Value("${meal-agent.summary.cron:0 0 19 * * ?}")
    private String cron;

    /**
     * 每天 19:00 (Asia/Shanghai) 触发。
     * zone = Asia/Shanghai, 避免应用部署在 UTC 时区时跑偏。
     */
    @Scheduled(cron = "${meal-agent.summary.cron:0 0 19 * * ?}", zone = "Asia/Shanghai")
    public void runDailySummary() {
        LocalDate today = LocalDate.now(ZoneId.of("Asia/Shanghai"));
        LocalDateTime startOfDay = today.atStartOfDay();
        LocalDateTime endOfDay = today.plusDays(1).atStartOfDay();

        // 找今天所有失败 / 过期 / 异常的订单
        List<Order> failedToday = orderRepository.findByStatusInAndUpdatedAtBetween(
                List.of(OrderStateMachine.FAILED.name(), OrderStateMachine.EXPIRED.name()),
                startOfDay, endOfDay);

        if (failedToday.isEmpty()) {
            log.info("[DAILY-SUMMARY] no failed orders today date={}", today);
            return;
        }

        // 按 userId 分组
        Map<Long, List<Order>> byUser = failedToday.stream()
                .collect(Collectors.groupingBy(Order::getUserId));

        log.info("[DAILY-SUMMARY] scanning date={} userCount={} orderCount={}",
                today, byUser.size(), failedToday.size());

        int pushed = 0;
        for (Map.Entry<Long, List<Order>> e : byUser.entrySet()) {
            Long userId = e.getKey();
            // 套餐检查: 免费用户 (FREE) 不推详细汇总, 避免骚扰 — 仅对 PRO/TEAM 推
            Subscription sub = planLimitService.getCurrentSubscription(userId).orElse(null);
            if (sub == null || "FREE".equals(sub.getPlan())) {
                log.debug("[DAILY-SUMMARY] skip free user userId={}", userId);
                continue;
            }
            List<String> summaries = e.getValue().stream()
                    .map(o -> "订单 #" + o.getId() + " " + o.getStatus())
                    .toList();
            try {
                subscriptionService.pushDailyFailureSummary(userId, summaries);
                pushed++;
            } catch (Exception ex) {
                log.warn("[DAILY-SUMMARY] push failed userId={} reason={}", userId, ex.getMessage());
            }
        }

        log.info("[DAILY-SUMMARY] pushed {} users, cron={}", pushed, cron);
    }
}
