package com.mealagent.risk;

import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;

import java.util.Optional;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.atLeastOnce;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

/**
 * AccountHealthService 单元测试 - 健康度评分边界值 (按 ADR 0006 §4)。
 * <p>
 * 关键阈值（默认配置, 来自 application.yml）:
 *   anomaly_7d <= 3  -> HEALTHY
 *   anomaly_7d >  3  -> RISKY     (即 4-5 区间)
 *   anomaly_7d >  5  -> CRITICAL  (即 6+)
 */
@ExtendWith(MockitoExtension.class)
class AccountHealthServiceTest {

    @Mock
    private AccountHealthRepository repository;

    @Mock
    private DegradationService degradationService;

    @Mock
    private com.mealagent.metrics.RiskMetrics riskMetrics;

    private RiskProperties riskProperties;
    private AccountHealthService service;

    @BeforeEach
    void setUp() {
        riskProperties = new RiskProperties();
        // 默认值: risky=3, critical=5
        service = new AccountHealthService(repository, degradationService, riskMetrics, riskProperties);
    }

    // ============== computeLevel 边界值 ==============

    @Test
    @DisplayName("computeLevel(0) -> HEALTHY (新用户, 零异常)")
    void computeLevel_zero() {
        assertEquals(AccountHealth.Health.HEALTHY, service.computeLevel(0));
    }

    @Test
    @DisplayName("computeLevel(3) -> HEALTHY (临界值, 3 是 HEALTHY 上限)")
    void computeLevel_threeIsStillHealthy() {
        assertEquals(AccountHealth.Health.HEALTHY, service.computeLevel(3));
    }

    @Test
    @DisplayName("computeLevel(4) -> RISKY (刚越线)")
    void computeLevel_fourIsRisky() {
        assertEquals(AccountHealth.Health.RISKY, service.computeLevel(4));
    }

    @Test
    @DisplayName("computeLevel(5) -> RISKY (RISKY 上限, 5 不是 CRITICAL)")
    void computeLevel_fiveIsStillRisky() {
        assertEquals(AccountHealth.Health.RISKY, service.computeLevel(5));
    }

    @Test
    @DisplayName("computeLevel(6) -> CRITICAL (刚越线)")
    void computeLevel_sixIsCritical() {
        assertEquals(AccountHealth.Health.CRITICAL, service.computeLevel(6));
    }

    @Test
    @DisplayName("computeLevel(100) -> CRITICAL (极端值)")
    void computeLevel_extremeValue() {
        assertEquals(AccountHealth.Health.CRITICAL, service.computeLevel(100));
    }

    @Test
    @DisplayName("computeLevel: 阈值可配置, 改小后边界同步移动")
    void computeLevel_configurableThresholds() {
        // 改成更激进的阈值
        riskProperties.setRiskyThreshold(1);
        riskProperties.setCriticalThreshold(2);
        assertEquals(AccountHealth.Health.HEALTHY, service.computeLevel(0));
        assertEquals(AccountHealth.Health.HEALTHY, service.computeLevel(1));
        assertEquals(AccountHealth.Health.RISKY, service.computeLevel(2));
        assertEquals(AccountHealth.Health.CRITICAL, service.computeLevel(3));
    }

    // ============== reportEvent 累加 ==============

    @Test
    @DisplayName("reportEvent: 首次 CART_SUCCESS, anomaly 不增加, cart_success7d +1")
    void reportEvent_cartSuccessDoesNotCountAsAnomaly() {
        when(repository.findById(100L)).thenReturn(Optional.empty());
        when(repository.save(any(AccountHealth.class)))
                .thenAnswer(inv -> inv.getArgument(0));

        AccountHealth h = service.reportEvent(
                new RiskEventType(100L, RiskEventType.Type.CART_SUCCESS, null, null));

        assertEquals(0, h.getAnomaly7d());
        assertEquals(1, h.getCartSuccess7d());
        assertEquals(AccountHealth.Health.HEALTHY, h.getHealth());
    }

    @Test
    @DisplayName("reportEvent: CAPTCHA 累加 anomaly +1, captcha_7d +1")
    void reportEvent_captcha() {
        AccountHealth init = AccountHealth.init(100L);
        when(repository.findById(100L)).thenReturn(Optional.of(init));
        when(repository.save(any(AccountHealth.class)))
                .thenAnswer(inv -> inv.getArgument(0));

        AccountHealth h = service.reportEvent(
                new RiskEventType(100L, RiskEventType.Type.CAPTCHA, "task-1", "captcha"));
        assertEquals(1, h.getAnomaly7d());
        assertEquals(1, h.getCaptcha7d());
        assertEquals(0, h.getLoginFail7d());
        assertEquals(AccountHealth.Health.HEALTHY, h.getHealth());
    }

    @Test
    @DisplayName("reportEvent: LOGIN_FAIL 累加 anomaly +1, login_fail_7d +1")
    void reportEvent_loginFail() {
        AccountHealth init = AccountHealth.init(100L);
        when(repository.findById(100L)).thenReturn(Optional.of(init));
        when(repository.save(any(AccountHealth.class)))
                .thenAnswer(inv -> inv.getArgument(0));

        AccountHealth h = service.reportEvent(
                new RiskEventType(100L, RiskEventType.Type.LOGIN_FAIL, null, null));
        assertEquals(1, h.getAnomaly7d());
        assertEquals(1, h.getLoginFail7d());
        assertEquals(0, h.getCaptcha7d());
    }

    @Test
    @DisplayName("reportEvent: 累加 4 次 CAPTCHA -> 升 RISKY, 触发降级")
    void reportEvent_4CaptchaEscalatesToRisky() {
        AccountHealth init = AccountHealth.init(100L);
        when(repository.findById(100L)).thenReturn(Optional.of(init));
        when(repository.save(any(AccountHealth.class)))
                .thenAnswer(inv -> inv.getArgument(0));

        for (int i = 0; i < 4; i++) {
            service.reportEvent(new RiskEventType(100L, RiskEventType.Type.CAPTCHA, null, null));
        }
        // 验证最后一次: 4 次 CAPTCHA 后 anomaly=4 -> RISKY
        verify(repository, atLeastOnce()).save(any(AccountHealth.class));
        // RISKY 触发 DegradationService.applyDegradation
        verify(degradationService).applyDegradation(100L, AccountHealth.Health.RISKY);
    }

    @Test
    @DisplayName("reportEvent: 累加 6 次 CAPTCHA -> 升 CRITICAL, 触发降级")
    void reportEvent_6CaptchaEscalatesToCritical() {
        AccountHealth init = AccountHealth.init(100L);
        when(repository.findById(100L)).thenReturn(Optional.of(init));
        when(repository.save(any(AccountHealth.class)))
                .thenAnswer(inv -> inv.getArgument(0));

        for (int i = 0; i < 6; i++) {
            service.reportEvent(new RiskEventType(100L, RiskEventType.Type.CAPTCHA, null, null));
        }
        verify(degradationService).applyDegradation(100L, AccountHealth.Health.CRITICAL);
    }

    @Test
    @DisplayName("reportEvent: 升级不变则不调 degradationService (HEALTHY 区间内)")
    void reportEvent_noTransitionNoDegradation() {
        AccountHealth init = AccountHealth.init(100L);
        when(repository.findById(100L)).thenReturn(Optional.of(init));
        when(repository.save(any(AccountHealth.class)))
                .thenAnswer(inv -> inv.getArgument(0));

        // 1 次 CAPTCHA: 1 -> 1, 还是 HEALTHY
        service.reportEvent(new RiskEventType(100L, RiskEventType.Type.CAPTCHA, null, null));
        verify(degradationService, never()).applyDegradation(any(), any());
    }

    @Test
    @DisplayName("reportEvent: 从 RISKY 降回 HEALTHY -> 调 clearCooldown")
    void reportEvent_recoverFromRisky() {
        // 准备一个 anomaly=4 (RISKY) 的健康度
        AccountHealth init = AccountHealth.init(100L);
        init.setAnomaly7d(4);
        init.setHealth(AccountHealth.Health.RISKY);
        when(repository.findById(100L)).thenReturn(Optional.of(init));
        when(repository.save(any(AccountHealth.class)))
                .thenAnswer(inv -> inv.getArgument(0));

        // 实际业务: 不会主动减少 anomaly_7d, 只能等 ScheduledHealthJob 周期重算
        // 但 computeLevel 在 anomaly=0 时确实会回 HEALTHY
        // 这里我们手动模拟"重算后回 HEALTHY"
        init.setAnomaly7d(0);
        service.reportEvent(new RiskEventType(100L, RiskEventType.Type.CART_SUCCESS, null, null));
        // CART_SUCCESS 不改 anomaly, 仍 0; 健康度变 HEALTHY -> clearCooldown
        verify(degradationService).clearCooldown(100L);
    }

    // ============== isInCooldown ==============

    @Test
    @DisplayName("isInCooldown: cooldownUntil 为 null -> false")
    void isInCooldown_noCooldown() {
        AccountHealth init = AccountHealth.init(100L);
        when(repository.findById(100L)).thenReturn(Optional.of(init));
        assertFalse(service.isInCooldown(100L));
    }

    @Test
    @DisplayName("isInCooldown: cooldownUntil 在未来 -> true")
    void isInCooldown_activeCooldown() {
        AccountHealth init = AccountHealth.init(100L);
        init.setCooldownUntil(java.time.LocalDateTime.now().plusHours(12));
        when(repository.findById(100L)).thenReturn(Optional.of(init));
        assertTrue(service.isInCooldown(100L));
    }

    @Test
    @DisplayName("isInCooldown: cooldownUntil 已过期 -> false")
    void isInCooldown_expiredCooldown() {
        AccountHealth init = AccountHealth.init(100L);
        init.setCooldownUntil(java.time.LocalDateTime.now().minusHours(1));
        when(repository.findById(100L)).thenReturn(Optional.of(init));
        assertFalse(service.isInCooldown(100L));
    }

    // ============== getOrInit ==============

    @Test
    @DisplayName("getOrInit: 不存在 -> 返回初始态 in-memory (不写库)")
    void getOrInit_createIfMissing() {
        when(repository.findById(999L)).thenReturn(Optional.empty());

        AccountHealth h = service.getOrInit(999L);
        assertNotNull(h);
        assertEquals(999L, h.getUserId());
        assertEquals(AccountHealth.Health.HEALTHY, h.getHealth());
        assertEquals(0, h.getAnomaly7d());
        // 不应触发 save
        verify(repository, never()).save(any());
    }

    // ============== 异常路径 ==============

    @Test
    @DisplayName("reportEvent: userId 为 null -> IllegalArgumentException")
    void reportEvent_userIdRequired() {
        assertThrows(IllegalArgumentException.class,
                () -> service.reportEvent(
                        new RiskEventType(null, RiskEventType.Type.CAPTCHA, null, null)));
    }

    private static void assertThrows(Class<? extends Throwable> expected, Runnable r) {
        try {
            r.run();
        } catch (Throwable t) {
            if (expected.isInstance(t)) {
                return;
            }
            throw new AssertionError("expected " + expected.getName() + " but got " + t, t);
        }
        throw new AssertionError("expected " + expected.getName() + " but no exception thrown");
    }
}
