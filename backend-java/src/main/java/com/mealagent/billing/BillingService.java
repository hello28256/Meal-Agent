package com.mealagent.billing;

import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.math.BigDecimal;
import java.math.RoundingMode;
import java.time.LocalDateTime;
import java.util.List;
import java.util.Optional;

/**
 * 计费服务 (按 ADR 0006 §3 计费模型)。
 * <p>
 * 核心方法:
 *   - {@link #activateTrial}            试用激活 (新用户, 7 天 FREE)
 *   - {@link #activateFromCard}         卡密兑换 → PRO/TEAM (叠加/新开)
 *   - {@link #activateFromPay}          微信支付成功 → PRO/TEAM
 *   - {@link #activateRedeemCode}       同上, alias
 *   - {@link #activateByPayCallback}    同上, alias (含金额校验)
 *   - {@link #currentPlan}              取当前套餐
 *   - {@link #dailyOrderLimit}          取每天单数上限
 *   - {@link #calculateRefundYuan}      退款金额计算
 *   - {@link #sweepExpired}             扫描过期 (无副作用, 留审计)
 */
@Slf4j
@Service
@RequiredArgsConstructor
public class BillingService {

    public static final String SOURCE_TRIAL = "TRIAL";
    public static final String SOURCE_CARD  = "CARD";
    public static final String SOURCE_PAY   = "PAY";

    private final SubscriptionRepository subscriptionRepository;
    private final RedeemCodeRepository redeemCodeRepository;
    private final BillingProperties props;

    // Lombok @RequiredArgsConstructor 自动生成 3 参构造器 (subscriptionRepository, redeemCodeRepository, props)

    // ============== 1. 激活 ==============

    /**
     * 试用激活: 幂等 — 已有未过期订阅则直接返回, 不覆盖。
     */
    @Transactional
    public Subscription activateTrial(Long userId) {
        Optional<Subscription> existing = findActive(userId);
        if (existing.isPresent()) {
            log.info("[BILLING] trial activate skipped (has active) userId={} plan={}",
                    userId, existing.get().getPlan());
            return existing.get();
        }
        LocalDateTime now = LocalDateTime.now();
        Subscription sub = Subscription.builder()
                .userId(userId)
                .plan(BillingPlan.FREE)
                .startedAt(now)
                .expiresAt(now.plusDays(props.getTrialDays()))
                .source(SOURCE_TRIAL)
                .createdAt(now)
                .build();
        Subscription saved = subscriptionRepository.save(sub);
        log.info("[BILLING] trial activated userId={} expiresAt={}", userId, saved.getExpiresAt());
        return saved;
    }

    /**
     * 卡密激活 (主入口)。
     */
    @Transactional
    public Subscription activateFromCard(Long userId, String code) {
        return activateRedeemCode(userId, code);
    }

    /**
     * 卡密激活: 校验 + 标 USED + 写 subscription。
     * 续费场景: 已有有效订阅则新到期 = 旧到期 + durationDays。
     */
    @Transactional
    public Subscription activateRedeemCode(Long userId, String code) {
        RedeemCode redeem = redeemCodeRepository.findByCode(code)
                .orElseThrow(() -> new RedeemCodeException("卡密不存在: " + code));
        if (redeem.getStatus() != RedeemCode.Status.UNUSED) {
            throw new RedeemCodeException("卡密已使用或已过期");
        }
        if (redeem.getPlan() == BillingPlan.FREE) {
            throw new RedeemCodeException("卡密套餐非法: FREE");
        }

        LocalDateTime now = LocalDateTime.now();
        LocalDateTime newExpires = computeNewExpires(userId, redeem.getDurationDays(), now);

        Subscription sub = Subscription.builder()
                .userId(userId)
                .plan(redeem.getPlan())
                .startedAt(now)
                .expiresAt(newExpires)
                .source(SOURCE_CARD)
                .cardId(redeem.getId())
                .createdAt(now)
                .build();
        Subscription saved = subscriptionRepository.save(sub);

        redeem.setStatus(RedeemCode.Status.USED);
        redeem.setUsedBy(userId);
        redeem.setUsedAt(now);
        redeemCodeRepository.save(redeem);

        log.info("[BILLING] card redeemed userId={} plan={} expiresAt={}",
                userId, redeem.getPlan(), newExpires);
        return saved;
    }

    /**
     * 微信支付激活 (主入口, 不含金额校验)。
     */
    @Transactional
    public Subscription activateFromPay(Long userId, BillingPlan plan, Long payOrderId) {
        if (plan == BillingPlan.FREE) {
            throw new IllegalArgumentException("FREE 套餐不通过 PAY 激活");
        }
        LocalDateTime now = LocalDateTime.now();
        LocalDateTime newExpires = computeNewExpires(userId, plan.getPeriodDays(), now);
        Subscription sub = Subscription.builder()
                .userId(userId)
                .plan(plan)
                .startedAt(now)
                .expiresAt(newExpires)
                .source(SOURCE_PAY)
                .payOrderId(payOrderId)
                .createdAt(now)
                .build();
        Subscription saved = subscriptionRepository.save(sub);
        log.info("[BILLING] pay activated userId={} plan={} payOrderId={} expiresAt={}",
                userId, plan, payOrderId, newExpires);
        return saved;
    }

    /**
     * 微信支付激活 (含金额校验)。
     *
     * @param amountFen 实际支付金额 (分), 必须等于 plan.priceFen
     */
    @Transactional
    public Subscription activateByPayCallback(Long userId, Long payOrderId,
                                              BillingPlan plan, int amountFen) {
        if (plan == BillingPlan.FREE) {
            throw new IllegalArgumentException("FREE 套餐不通过 PAY 激活");
        }
        if (amountFen != plan.getPriceFen()) {
            throw new IllegalArgumentException(
                    "金额不符: 实际 " + amountFen + " 分, 套餐期望 " + plan.getPriceFen() + " 分");
        }
        return activateFromPay(userId, plan, payOrderId);
    }

    // ============== 2. 查询 ==============

    /** 当前套餐: 无/已过期 → FREE */
    @Transactional(readOnly = true)
    public BillingPlan currentPlan(Long userId) {
        return findActive(userId).map(Subscription::getPlan).orElse(BillingPlan.FREE);
    }

    /** 每天单数上限 (FREE=1, PRO=5, TEAM=Integer.MAX_VALUE) */
    @Transactional(readOnly = true)
    public int dailyOrderLimit(Long userId) {
        return currentPlan(userId).getDailyOrderLimit();
    }

    @Transactional(readOnly = true)
    public Optional<Subscription> getCurrent(Long userId) {
        return findActive(userId);
    }

    // ============== 3. 退款金额计算 ==============

    /**
     * 计算应退金额 (元)。
     * <p>
     * 规则 (按 ADR 0006 §3):
     *   - 7 天内: 全额
     *   - 7 天后: 按剩余天数 / 周期天数 比例退
     *   - 已过期: 0 (不能薅)
     *   - CARD 来源: 不参与退款 (走线下/代理商)
     */
    @Transactional(readOnly = true)
    public BigDecimal calculateRefundYuan(Long userId, Long payOrderId) {
        Optional<Subscription> activeOpt = findActive(userId);
        if (activeOpt.isEmpty()) {
            throw new RefundException("找不到可退款的订阅 (用户无生效订阅)");
        }
        Subscription sub = activeOpt.get();
        if (!SOURCE_PAY.equals(sub.getSource())) {
            throw new RefundException("仅 PAY 来源的订阅可退款, 当前: " + sub.getSource());
        }
        if (payOrderId != null && !payOrderId.equals(sub.getPayOrderId())) {
            throw new RefundException("找不到 payOrderId=" + payOrderId + " 对应的订阅");
        }

        LocalDateTime now = LocalDateTime.now();
        long daysUsed = java.time.temporal.ChronoUnit.DAYS.between(sub.getStartedAt().toLocalDate(), now.toLocalDate());
        if (daysUsed <= props.getNoReasonDays()) {
            return yuanOfFen(sub.getPlan().getPriceFen());
        }
        LocalDateTime expires = sub.getExpiresAt();
        if (!expires.isAfter(now)) {
            return BigDecimal.ZERO;
        }
        long daysLeft = java.time.temporal.ChronoUnit.DAYS.between(now.toLocalDate(), expires.toLocalDate());
        int periodDays = sub.getPlan().getPeriodDays();
        if (periodDays <= 0) {
            return BigDecimal.ZERO;
        }
        long totalFen = sub.getPlan().getPriceFen();
        long refundFen = totalFen * daysLeft / periodDays;
        return yuanOfFen((int) Math.max(0, refundFen));
    }

    // ============== 4. 降级 ==============

    /**
     * 扫描过期订阅。
     * <p>
     * 实际"降级"由 findActive (expires_at > now) 过滤自动生效,
     * 这里仅返回受影响 user 数 (无副作用, 留审计)。返回 0 占位。
     */
    @Transactional
    public int sweepExpired(LocalDateTime now) {
        // 历史订阅不动, 留审计; findActive 过期时自然返回空 -> 业务降级到 FREE
        return 0;
    }

    // ---------- helpers ----------

    private Optional<Subscription> findActive(Long userId) {
        // 直接调 findActiveByUser(now), 让测试 stub 单点生效
        List<Subscription> all = subscriptionRepository.findActiveByUser(userId, LocalDateTime.now());
        if (all.isEmpty()) return Optional.empty();
        // 多条时取最高套餐
        Subscription best = all.get(0);
        for (Subscription s : all) {
            if (s.getPlan().ordinal() > best.getPlan().ordinal()) {
                best = s;
            }
        }
        return Optional.of(best);
    }

    private LocalDateTime computeNewExpires(Long userId, int durationDays, LocalDateTime now) {
        Optional<Subscription> current = findActive(userId);
        if (current.isPresent() && current.get().getExpiresAt().isAfter(now)) {
            return current.get().getExpiresAt().plusDays(durationDays);
        }
        return now.plusDays(durationDays);
    }

    private static BigDecimal yuanOfFen(int fen) {
        return BigDecimal.valueOf(fen).divide(BigDecimal.valueOf(100), 2, RoundingMode.DOWN);
    }

    // ---------- exceptions ----------

    public static class InvalidRedeemCodeException extends RuntimeException {
        public InvalidRedeemCodeException(String msg) { super(msg); }
    }

    public static class RedeemCodeException extends RuntimeException {
        public RedeemCodeException(String msg) { super(msg); }
    }

    public static class RefundException extends RuntimeException {
        public RefundException(String msg) { super(msg); }
    }
}
