package com.mealagent.risk;

import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.time.LocalDateTime;

/**
 * 降级服务（按 ADR 0006 §4）。
 * <p>
 * RISKY   → 24h 冷却 + 调度频率降为 50%
 * CRITICAL → 7d 冷却 + 通知用户"建议更换美团账号"
 * <p>
 * 冷却到期由 ScheduledHealthJob 每小时重算时清掉（如果 anomaly 计数已回落到 HEALTHY）。
 */
@Slf4j
@Service
@RequiredArgsConstructor
public class DegradationService {

    private final AccountHealthRepository repository;
    private final RiskProperties riskProperties;

    /** 应用降级：写入 cooldown_until。已被 AccountHealthService.reportEvent 调用。 */
    @Transactional
    public void applyDegradation(Long userId, AccountHealth.Health level) {
        AccountHealth h = repository.findById(userId)
                .orElseGet(() -> AccountHealth.init(userId));
        LocalDateTime until;
        if (level == AccountHealth.Health.CRITICAL) {
            until = LocalDateTime.now().plusDays(riskProperties.getCriticalCooldownDays());
        } else if (level == AccountHealth.Health.RISKY) {
            until = LocalDateTime.now().plusHours(riskProperties.getRiskyCooldownHours());
        } else {
            return; // HEALTHY 不需要冷却
        }
        h.setHealth(level);
        h.setCooldownUntil(until);
        repository.save(h);
        log.warn("[DEBUG] Degradation applied userId={} level={} until={}",
                userId, level, until);
    }

    /** 解除冷却（恢复 HEALTHY 时调用） */
    @Transactional
    public void clearCooldown(Long userId) {
        repository.findById(userId).ifPresent(h -> {
            if (h.getCooldownUntil() != null) {
                h.setCooldownUntil(null);
                repository.save(h);
                log.info("[DEBUG] Cooldown cleared userId={}", userId);
            }
        });
    }

    /**
     * 获取调度频率系数。
     * RISKY → 0.5（每秒最多 0.5 个任务）
     * CRITICAL → 0.0（不下发）
     * HEALTHY → 1.0
     * 供 ScheduleConfig 中 Quartz / 调度器读。
     */
    public double scheduleFrequencyFactor(Long userId) {
        AccountHealth h = repository.findById(userId)
                .orElseGet(() -> AccountHealth.init(userId));
        return switch (h.getHealth()) {
            case HEALTHY -> 1.0;
            case RISKY -> 0.5;
            case CRITICAL -> 0.0;
        };
    }
}
