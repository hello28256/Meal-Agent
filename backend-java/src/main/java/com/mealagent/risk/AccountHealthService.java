package com.mealagent.risk;

import com.mealagent.metrics.RiskMetrics;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.time.LocalDateTime;

/**
 * 账号健康度评分服务（按 ADR 0006 §4）。
 * <p>
 * 设计要点:
 *   - 入参: 异常事件类型
 *   - 行为: 累加对应计数器，CRITICAL 后 cooldown 生效
 *   - 输出: 写回 account_health 表 + 触发 Prometheus 指标
 *   - 周期: ScheduledHealthJob 每小时重算一次所有用户
 * <p>
 * 加分权重（实际只用 anomaly_7d 一个总数判定等级，captcha/login_fail 是细分计数器）:
 *   CAPTCHA        → +1 anomaly
 *   LOGIN_EXPIRED  → +1 anomaly
 *   LOGIN_FAIL     → +1 anomaly
 *   UI_CHANGED     → +1 anomaly
 *   TOAST_ERROR    → +1 anomaly
 *   CART_SUCCESS   → +1 cart_success（分母）
 */
@Slf4j
@Service
@RequiredArgsConstructor
public class AccountHealthService {

    private final AccountHealthRepository repository;
    private final DegradationService degradationService;
    private final RiskMetrics riskMetrics;
    private final RiskProperties riskProperties;

    /**
     * 上报一个异常事件，更新健康度并触发降级（必要时）。
     * 任何来源（Agent / JOB / REST）都走这个方法。
     */
    @Transactional
    public AccountHealth reportEvent(RiskEventType event) {
        Long userId = event.getUserId();
        if (userId == null) {
            throw new IllegalArgumentException("userId is required");
        }
        AccountHealth health = repository.findById(userId)
                .orElseGet(() -> AccountHealth.init(userId));

        // 累加对应字段
        switch (event.getType()) {
            case CAPTCHA -> {
                health.setAnomaly7d(health.getAnomaly7d() + 1);
                health.setCaptcha7d(health.getCaptcha7d() + 1);
            }
            case LOGIN_EXPIRED -> health.setAnomaly7d(health.getAnomaly7d() + 1);
            case LOGIN_FAIL -> {
                health.setAnomaly7d(health.getAnomaly7d() + 1);
                health.setLoginFail7d(health.getLoginFail7d() + 1);
            }
            case UI_CHANGED, TOAST_ERROR ->
                    health.setAnomaly7d(health.getAnomaly7d() + 1);
            case CART_SUCCESS ->
                    health.setCartSuccess7d(health.getCartSuccess7d() + 1);
        }

        // 重算等级
        AccountHealth.Health newLevel = computeLevel(health.getAnomaly7d());
        AccountHealth.Health oldLevel = health.getHealth();
        health.setHealth(newLevel);

        AccountHealth saved = repository.save(health);
        log.info("[DEBUG] RiskEvent userId={} type={} anomaly={} {} -> {}",
                userId, event.getType(), health.getAnomaly7d(), oldLevel, newLevel);

        // 触发降级 / 解除
        if (oldLevel != newLevel) {
            if (newLevel == AccountHealth.Health.HEALTHY) {
                // 等级回落为健康，解除冷却
                degradationService.clearCooldown(userId);
            } else {
                degradationService.applyDegradation(userId, newLevel);
            }
            riskMetrics.healthTransition(userId, oldLevel.name(), newLevel.name());
        }
        riskMetrics.eventCount(userId, event.getType().name());
        return saved;
    }

    /** 查询某用户健康度（不存在则返回初始态 in-memory，不写库） */
    @Transactional(readOnly = true)
    public AccountHealth getOrInit(Long userId) {
        return repository.findById(userId).orElseGet(() -> AccountHealth.init(userId));
    }

    /** 是否处于冷却期。供调度系统调用，决定是否下发新任务。 */
    public boolean isInCooldown(Long userId) {
        AccountHealth h = getOrInit(userId);
        return h.getCooldownUntil() != null && h.getCooldownUntil().isAfter(LocalDateTime.now());
    }

    /** 判定等级（纯函数，便于测试） */
    AccountHealth.Health computeLevel(int anomaly7d) {
        if (anomaly7d > riskProperties.getCriticalThreshold()) {
            return AccountHealth.Health.CRITICAL;
        }
        if (anomaly7d > riskProperties.getRiskyThreshold()) {
            return AccountHealth.Health.RISKY;
        }
        return AccountHealth.Health.HEALTHY;
    }
}
