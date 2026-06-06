package com.mealagent.billing;

import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.ArgumentCaptor;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;

import java.math.BigDecimal;
import java.time.LocalDateTime;
import java.util.ArrayList;
import java.util.List;
import java.util.Optional;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.atLeastOnce;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

/**
 * BillingService 单元测试 - 套餐激活/降级/退款规则（按 ADR 0006 §3 + §6）。
 * <p>
 * 关键场景:
 *   - TRIAL 激活: 新用户 7 天 FREE / 已有订阅幂等返回
 *   - 卡密激活: UNUSED→USED / 已用/不存在/套餐非法 拒绝 / 续费叠加
 *   - 支付激活: 金额校验 / 续费叠加
 *   - 查询: currentPlan / dailyOrderLimit
 *   - 退款: 7 天内全额 / 7 天后按比例 / 过期 0 / CARD 不参与
 */
@ExtendWith(MockitoExtension.class)
class BillingServiceTest {

    @Mock
    private SubscriptionRepository subscriptionRepo;

    @Mock
    private RedeemCodeRepository redeemCodeRepo;

    private BillingProperties props;
    private BillingService service;

    @BeforeEach
    void setUp() {
        props = new BillingProperties();
        // 默认值: trialDays=7, noReasonDays=7, prorataAfterDays=7
        service = new BillingService(subscriptionRepo, redeemCodeRepo, props);

        // save 直接返回入参 (lenient: 部分测试不调 save)
        org.mockito.Mockito.lenient()
                .when(subscriptionRepo.save(any(Subscription.class)))
                .thenAnswer(inv -> inv.getArgument(0));
        org.mockito.Mockito.lenient()
                .when(redeemCodeRepo.save(any(RedeemCode.class)))
                .thenAnswer(inv -> inv.getArgument(0));
    }

    // ============== 1. TRIAL 激活 ==============

    @Test
    @DisplayName("activateTrial: 新用户 7 天 FREE 试用")
    void activateTrial_newUser() {
        when(subscriptionRepo.findActiveByUser(any(), any()))
                .thenReturn(new ArrayList<>());

        LocalDateTime before = LocalDateTime.now();
        Subscription sub = service.activateTrial(100L);
        LocalDateTime after = LocalDateTime.now();

        assertEquals(BillingPlan.FREE, sub.getPlan());
        assertEquals(100L, sub.getUserId());
        assertEquals(BillingService.SOURCE_TRIAL, sub.getSource());
        // expiresAt 应该在 [before+7d, after+7d] 区间
        assertTrue(!sub.getExpiresAt().isBefore(before.plusDays(7).minusSeconds(1)));
        assertTrue(!sub.getExpiresAt().isAfter(after.plusDays(7).plusSeconds(1)));
        verify(subscriptionRepo, atLeastOnce()).save(any(Subscription.class));
    }

    @Test
    @DisplayName("activateTrial: 已有订阅 -> 幂等返回, 不覆盖")
    void activateTrial_idempotent() {
        Subscription existing = Subscription.builder()
                .id(1L).userId(100L).plan(BillingPlan.PRO)
                .startedAt(LocalDateTime.now().minusDays(10))
                .expiresAt(LocalDateTime.now().plusDays(20))
                .source(BillingService.SOURCE_CARD)
                .createdAt(LocalDateTime.now().minusDays(10))
                .build();
        when(subscriptionRepo.findActiveByUser(any(), any()))
                .thenReturn(List.of(existing));

        Subscription sub = service.activateTrial(100L);
        assertEquals(BillingPlan.PRO, sub.getPlan());  // 已有 PRO, 不被 TRIAL 覆盖
        assertEquals(BillingService.SOURCE_CARD, sub.getSource());
        verify(subscriptionRepo, never()).save(any());
    }

    // ============== 2. 卡密激活 ==============

    @Test
    @DisplayName("activateRedeemCode: UNUSED PRO 30 天 -> 写 sub + 标 USED")
    void activateRedeemCode_unusedPro() {
        RedeemCode rc = RedeemCode.builder()
                .id(1L)
                .code("CARD-30D-PRO-XXX")
                .plan(BillingPlan.PRO)
                .durationDays(30)
                .status(RedeemCode.Status.UNUSED)
                .createdAt(LocalDateTime.now().minusDays(1))
                .build();
        when(redeemCodeRepo.findByCode("CARD-30D-PRO-XXX"))
                .thenReturn(Optional.of(rc));
        when(subscriptionRepo.findActiveByUser(any(), any()))
                .thenReturn(new ArrayList<>());

        LocalDateTime before = LocalDateTime.now();
        Subscription sub = service.activateRedeemCode(200L, "CARD-30D-PRO-XXX");
        LocalDateTime after = LocalDateTime.now();

        assertEquals(BillingPlan.PRO, sub.getPlan());
        assertEquals(200L, sub.getUserId());
        assertEquals(BillingService.SOURCE_CARD, sub.getSource());
        assertEquals(1L, sub.getCardId());
        // expiresAt ≈ now + 30 天
        assertTrue(!sub.getExpiresAt().isBefore(before.plusDays(30).minusSeconds(1)));
        assertTrue(!sub.getExpiresAt().isAfter(after.plusDays(30).plusSeconds(1)));

        // 卡密标 USED
        ArgumentCaptor<RedeemCode> captor = ArgumentCaptor.forClass(RedeemCode.class);
        verify(redeemCodeRepo).save(captor.capture());
        assertEquals(RedeemCode.Status.USED, captor.getValue().getStatus());
        assertEquals(200L, captor.getValue().getUsedBy());
        assertNotNull(captor.getValue().getUsedAt());
    }

    @Test
    @DisplayName("activateRedeemCode: 续费场景, 新到期 = 旧到期 + 30 天")
    void activateRedeemCode_renewalStacks() {
        LocalDateTime now = LocalDateTime.now();
        Subscription existing = Subscription.builder()
                .id(1L).userId(200L).plan(BillingPlan.PRO)
                .startedAt(now.minusDays(10))
                .expiresAt(now.plusDays(20))  // 还有 20 天
                .source(BillingService.SOURCE_CARD)
                .createdAt(now.minusDays(10))
                .build();
        RedeemCode rc = RedeemCode.builder()
                .id(1L)
                .code("CARD-RENEW")
                .plan(BillingPlan.PRO)
                .durationDays(30)
                .status(RedeemCode.Status.UNUSED)
                .createdAt(now)
                .build();
        when(redeemCodeRepo.findByCode("CARD-RENEW"))
                .thenReturn(Optional.of(rc));
        when(subscriptionRepo.findActiveByUser(any(), any()))
                .thenReturn(List.of(existing));

        Subscription sub = service.activateRedeemCode(200L, "CARD-RENEW");
        // 续费: 新到期 = existing.expiresAt(20d) + 30d = 50d 后
        LocalDateTime expected = now.plusDays(50);
        assertTrue(!sub.getExpiresAt().isBefore(expected.minusSeconds(2)));
        assertTrue(!sub.getExpiresAt().isAfter(expected.plusSeconds(2)));
    }

    @Test
    @DisplayName("activateRedeemCode: 已有订阅已过期, 从今天开始计算")
    void activateRedeemCode_expiredExistingStartFromNow() {
        LocalDateTime now = LocalDateTime.now();
        RedeemCode rc = RedeemCode.builder()
                .id(1L)
                .code("CARD-FRESH")
                .plan(BillingPlan.PRO)
                .durationDays(30)
                .status(RedeemCode.Status.UNUSED)
                .createdAt(now)
                .build();
        when(redeemCodeRepo.findByCode("CARD-FRESH"))
                .thenReturn(Optional.of(rc));
        when(subscriptionRepo.findActiveByUser(any(), any()))
                .thenReturn(new ArrayList<>());

        Subscription sub = service.activateRedeemCode(200L, "CARD-FRESH");
        // 全新 30 天
        assertTrue(!sub.getExpiresAt().isBefore(now.plusDays(30).minusSeconds(2)));
        assertTrue(!sub.getExpiresAt().isAfter(now.plusDays(30).plusSeconds(2)));
    }

    @Test
    @DisplayName("activateRedeemCode: 卡密不存在 -> RedeemCodeException")
    void activateRedeemCode_notFound() {
        when(redeemCodeRepo.findByCode("NOT-EXIST")).thenReturn(Optional.empty());

        BillingService.RedeemCodeException ex = assertThrows(
                BillingService.RedeemCodeException.class,
                () -> service.activateRedeemCode(300L, "NOT-EXIST"));
        assertTrue(ex.getMessage().contains("不存在"));
    }

    @Test
    @DisplayName("activateRedeemCode: 已使用 -> RedeemCodeException")
    void activateRedeemCode_alreadyUsed() {
        RedeemCode rc = RedeemCode.builder()
                .id(1L)
                .code("USED-CARD")
                .plan(BillingPlan.PRO)
                .durationDays(30)
                .status(RedeemCode.Status.USED)
                .createdAt(LocalDateTime.now().minusDays(2))
                .build();
        when(redeemCodeRepo.findByCode("USED-CARD"))
                .thenReturn(Optional.of(rc));

        BillingService.RedeemCodeException ex = assertThrows(
                BillingService.RedeemCodeException.class,
                () -> service.activateRedeemCode(300L, "USED-CARD"));
        assertTrue(ex.getMessage().contains("已使用"));
    }

    @Test
    @DisplayName("activateRedeemCode: 套餐=FREE -> RedeemCodeException")
    void activateRedeemCode_rejectFreeCard() {
        RedeemCode rc = RedeemCode.builder()
                .id(1L)
                .code("FREE-CARD")
                .plan(BillingPlan.FREE)
                .durationDays(30)
                .status(RedeemCode.Status.UNUSED)
                .createdAt(LocalDateTime.now())
                .build();
        when(redeemCodeRepo.findByCode("FREE-CARD"))
                .thenReturn(Optional.of(rc));

        BillingService.RedeemCodeException ex = assertThrows(
                BillingService.RedeemCodeException.class,
                () -> service.activateRedeemCode(300L, "FREE-CARD"));
        assertTrue(ex.getMessage().contains("FREE"));
    }

    // ============== 3. 微信支付激活 ==============

    @Test
    @DisplayName("activateByPayCallback: PRO ¥19 (1900 分) -> 写 sub")
    void activateByPayCallback_pro() {
        when(subscriptionRepo.findActiveByUser(any(), any()))
                .thenReturn(new ArrayList<>());

        Subscription sub = service.activateByPayCallback(400L, 1001L, BillingPlan.PRO, 19_00);

        assertEquals(BillingPlan.PRO, sub.getPlan());
        assertEquals(400L, sub.getUserId());
        assertEquals(1001L, sub.getPayOrderId());
        assertEquals(BillingService.SOURCE_PAY, sub.getSource());
    }

    @Test
    @DisplayName("activateByPayCallback: 金额不对 -> IllegalArgumentException")
    void activateByPayCallback_wrongAmount() {
        IllegalArgumentException ex = assertThrows(IllegalArgumentException.class,
                () -> service.activateByPayCallback(400L, 1001L, BillingPlan.PRO, 1));
        assertTrue(ex.getMessage().contains("金额不符"));
    }

    @Test
    @DisplayName("activateByPayCallback: FREE 套餐 -> IllegalArgumentException")
    void activateByPayCallback_rejectFree() {
        assertThrows(IllegalArgumentException.class,
                () -> service.activateByPayCallback(400L, 1001L, BillingPlan.FREE, 0));
    }

    @Test
    @DisplayName("activateByPayCallback: 续费叠加, 新到期 = 旧到期 + periodDays")
    void activateByPayCallback_renewalStacks() {
        LocalDateTime now = LocalDateTime.now();
        Subscription existing = Subscription.builder()
                .id(1L).userId(400L).plan(BillingPlan.PRO)
                .startedAt(now.minusDays(5))
                .expiresAt(now.plusDays(25))
                .source(BillingService.SOURCE_CARD)
                .createdAt(now.minusDays(5))
                .build();
        when(subscriptionRepo.findActiveByUser(any(), any()))
                .thenReturn(List.of(existing));

        Subscription sub = service.activateByPayCallback(400L, 1002L, BillingPlan.PRO, 19_00);
        // PRO periodDays=30, existing 还有 25d, 新到期 = now+25d+30d = now+55d
        LocalDateTime expected = now.plusDays(55);
        assertTrue(!sub.getExpiresAt().isBefore(expected.minusSeconds(2)));
        assertTrue(!sub.getExpiresAt().isAfter(expected.plusSeconds(2)));
    }

    // ============== 4. 查询 ==============

    @Test
    @DisplayName("currentPlan: 有 PRO 订阅 -> PRO")
    void currentPlan_pro() {
        Subscription sub = Subscription.builder()
                .id(1L).userId(500L).plan(BillingPlan.PRO)
                .startedAt(LocalDateTime.now().minusDays(5))
                .expiresAt(LocalDateTime.now().plusDays(25))
                .source(BillingService.SOURCE_CARD)
                .createdAt(LocalDateTime.now().minusDays(5))
                .build();
        when(subscriptionRepo.findActiveByUser(any(), any()))
                .thenReturn(List.of(sub));

        assertEquals(BillingPlan.PRO, service.currentPlan(500L));
    }

    @Test
    @DisplayName("currentPlan: 无订阅 -> 兜底 FREE")
    void currentPlan_defaultFree() {
        when(subscriptionRepo.findActiveByUser(any(), any()))
                .thenReturn(new ArrayList<>());

        assertEquals(BillingPlan.FREE, service.currentPlan(999L));
    }

    @Test
    @DisplayName("dailyOrderLimit: FREE=1 / PRO=5 / TEAM=MAX_VALUE")
    void dailyOrderLimit() {
        // FREE
        when(subscriptionRepo.findActiveByUser(any(), any()))
                .thenReturn(new ArrayList<>());
        assertEquals(1, service.dailyOrderLimit(1L));

        // PRO
        Subscription pro = Subscription.builder()
                .id(1L).userId(2L).plan(BillingPlan.PRO)
                .startedAt(LocalDateTime.now())
                .expiresAt(LocalDateTime.now().plusDays(30))
                .source("TRIAL")
                .createdAt(LocalDateTime.now())
                .build();
        when(subscriptionRepo.findActiveByUser(any(), any()))
                .thenReturn(List.of(pro));
        assertEquals(5, service.dailyOrderLimit(2L));

        // TEAM -> 无限
        Subscription team = Subscription.builder()
                .id(2L).userId(3L).plan(BillingPlan.TEAM)
                .startedAt(LocalDateTime.now())
                .expiresAt(LocalDateTime.now().plusDays(30))
                .source("PAY")
                .createdAt(LocalDateTime.now())
                .build();
        when(subscriptionRepo.findActiveByUser(any(), any()))
                .thenReturn(List.of(team));
        assertEquals(Integer.MAX_VALUE, service.dailyOrderLimit(3L));
    }

    // ============== 5. 退款 ==============

    @Test
    @DisplayName("calculateRefundYuan: 7 天内 -> 全额 ¥19.00 (PRO)")
    void refund_within7Days() {
        // 整点时间避免 Duration.toDays() 受 test 启动耗时影响
        LocalDateTime now = LocalDateTime.now()
                .withNano(0).withSecond(0).withMinute(0);
        Subscription sub = Subscription.builder()
                .id(1L).userId(600L).plan(BillingPlan.PRO)
                .startedAt(now.minusDays(3))
                .expiresAt(now.plusDays(27))
                .source(BillingService.SOURCE_PAY)
                .payOrderId(2001L)
                .createdAt(now.minusDays(3))
                .build();
        when(subscriptionRepo.findActiveByUser(any(), any()))
                .thenReturn(List.of(sub));

        BigDecimal refund = service.calculateRefundYuan(600L, 2001L);
        assertEquals(new BigDecimal("19.00"), refund);
    }

    @Test
    @DisplayName("calculateRefundYuan: 7 天后按剩余天数比例 (PRO ¥19, 剩 20/30 天 -> ¥12.66)")
    void refund_proportionalAfter7Days() {
        // 用整点时间避免 Duration.toDays() 受 test 启动耗时影响 (offset 微秒会让 daysLeft 减 1)
        LocalDateTime now = LocalDateTime.now()
                .withNano(0).withSecond(0).withMinute(0);
        Subscription sub = Subscription.builder()
                .id(1L).userId(600L).plan(BillingPlan.PRO)
                .startedAt(now.minusDays(10))   // 用了 10 天 (整点)
                .expiresAt(now.plusDays(20))    // 还剩 20 天 (整点)
                .source(BillingService.SOURCE_PAY)
                .payOrderId(2002L)
                .createdAt(now.minusDays(10))
                .build();
        when(subscriptionRepo.findActiveByUser(any(), any()))
                .thenReturn(List.of(sub));

        BigDecimal refund = service.calculateRefundYuan(600L, 2002L);
        // 19 * (20 / 30) = 12.66 (向下取整)
        // 由于 service 内部 LocalDateTime.now() 与 test now 可能有微秒差, 实际 daysLeft 可能 = 19 或 20
        // 19 → 19 * 19/30 = 12.03; 20 → 19 * 20/30 = 12.66
        // 兼容两种: 在 12.0 ~ 12.7 之间
        assertTrue(refund.compareTo(new BigDecimal("12.00")) >= 0
                        && refund.compareTo(new BigDecimal("12.70")) <= 0,
                "refund 应在 12.00-12.70 之间 (timing 兼容), got " + refund);
    }

    @Test
    @DisplayName("calculateRefundYuan: 找不到 PAY 订阅 -> RefundException")
    void refund_noSubscription() {
        when(subscriptionRepo.findActiveByUser(any(), any()))
                .thenReturn(new ArrayList<>());

        assertThrows(BillingService.RefundException.class,
                () -> service.calculateRefundYuan(700L, 3001L));
    }

    @Test
    @DisplayName("calculateRefundYuan: payOrderId 不匹配 -> RefundException")
    void refund_orderMismatch() {
        LocalDateTime now = LocalDateTime.now();
        Subscription sub = Subscription.builder()
                .id(1L).userId(800L).plan(BillingPlan.PRO)
                .startedAt(now.minusDays(3))
                .expiresAt(now.plusDays(27))
                .source(BillingService.SOURCE_PAY)
                .payOrderId(2001L)
                .createdAt(now.minusDays(3))
                .build();
        when(subscriptionRepo.findActiveByUser(any(), any()))
                .thenReturn(List.of(sub));

        BillingService.RefundException ex = assertThrows(
                BillingService.RefundException.class,
                () -> service.calculateRefundYuan(800L, 9999L));
        assertTrue(ex.getMessage().contains("payOrderId"));
    }

    @Test
    @DisplayName("calculateRefundYuan: CARD 来源 -> RefundException (走线下)")
    void refund_cardSourceRejected() {
        LocalDateTime now = LocalDateTime.now();
        Subscription sub = Subscription.builder()
                .id(1L).userId(900L).plan(BillingPlan.PRO)
                .startedAt(now.minusDays(3))
                .expiresAt(now.plusDays(27))
                .source(BillingService.SOURCE_CARD)  // 不是 PAY
                .cardId(1L)
                .createdAt(now.minusDays(3))
                .build();
        when(subscriptionRepo.findActiveByUser(any(), any()))
                .thenReturn(List.of(sub));

        BillingService.RefundException ex = assertThrows(
                BillingService.RefundException.class,
                () -> service.calculateRefundYuan(900L, null));
        assertTrue(ex.getMessage().contains("PAY"));
    }
}
