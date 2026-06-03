package com.mealagent.risk;

import com.mealagent.metrics.RiskMetrics;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;

import java.time.LocalDateTime;

/**
 * 定时健康度复算（按 ADR 0006 §4）。
 * <p>
 * 每小时一次:
 *   1. 遍历所有 user
 *   2. 重新计算 health 等级（基于 anomaly_7d）
 *   3. 如果 cooldown_until 已过且健康度回落 HEALTHY → 清掉 cooldown
 *   4. 上报 Prometheus 指标（每用户当前 health）
 * <p>
 * 注意: 重算不会"清零" anomaly_7d — 那是 7 天滚动窗口的活，由 Agent 上报时累加即可，
 *       阶段 5 计划写一个清理 job 把超过 7 天的异常衰减掉。本阶段不做。
 */
@Slf4j
@Component
@RequiredArgsConstructor
public class ScheduledHealthJob {

    private final AccountHealthRepository healthRepository;
    private final AccountHealthService healthService;
    private final RiskMetrics riskMetrics;

    /** 每小时第 5 分钟跑一次 */
    @Scheduled(cron = "0 5 * * * *")
    public void recomputeAll() {
        long start = System.currentTimeMillis();
        int total = 0;
        int critical = 0;
        int risky = 0;
        int healthy = 0;
        for (AccountHealth h : healthRepository.findAll()) {
            AccountHealth.Health newLevel = healthService.computeLevel(h.getAnomaly7d());
            boolean changed = newLevel != h.getHealth();
            h.setHealth(newLevel);
            // 冷却到期
            if (h.getCooldownUntil() != null && h.getCooldownUntil().isBefore(LocalDateTime.now())) {
                if (newLevel == AccountHealth.Health.HEALTHY) {
                    h.setCooldownUntil(null);
                }
            }
            healthRepository.save(h);
            total++;
            switch (newLevel) {
                case CRITICAL -> critical++;
                case RISKY -> risky++;
                case HEALTHY -> healthy++;
            }
            if (changed) {
                log.info("[DEBUG] Health recompute userId={} -> {}", h.getUserId(), newLevel);
            }
        }
        long ms = System.currentTimeMillis() - start;
        log.info("[DEBUG] Health recompute done: total={} healthy={} risky={} critical={} took={}ms",
                total, healthy, risky, critical, ms);
        riskMetrics.healthSummary(total, healthy, risky, critical);
    }
}
