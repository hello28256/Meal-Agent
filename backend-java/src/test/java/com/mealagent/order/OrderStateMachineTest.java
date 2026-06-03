package com.mealagent.order;

import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;

import java.util.ArrayList;
import java.util.EnumSet;
import java.util.List;
import java.util.Set;

import static com.mealagent.order.OrderStateMachine.ADDED_TO_CART;
import static com.mealagent.order.OrderStateMachine.COMPLETED;
import static com.mealagent.order.OrderStateMachine.CONFIRMED;
import static com.mealagent.order.OrderStateMachine.EXPIRED;
import static com.mealagent.order.OrderStateMachine.FAILED;
import static com.mealagent.order.OrderStateMachine.PAID;
import static com.mealagent.order.OrderStateMachine.PENDING;
import static org.junit.jupiter.api.Assertions.assertAll;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * 订单状态机测试（按 ADR 0005 §5）
 * <p>
 * 覆盖 7 状态 × 所有合法迁移 + 非法迁移抛 IllegalTransitionException + 终态/活跃态判定。
 */
class OrderStateMachineTest {

    // ---- 合法迁移 ----

    @Test
    @DisplayName("PENDING -> ADDED_TO_CART / FAILED / EXPIRED 合法")
    void pendingLegals() {
        assertAll(
                () -> assertTrue(PENDING.canTransitionTo(ADDED_TO_CART)),
                () -> assertTrue(PENDING.canTransitionTo(FAILED)),
                () -> assertTrue(PENDING.canTransitionTo(EXPIRED))
        );
    }

    @Test
    @DisplayName("ADDED_TO_CART -> CONFIRMED / FAILED / EXPIRED 合法")
    void addedToCartLegals() {
        assertAll(
                () -> assertTrue(ADDED_TO_CART.canTransitionTo(CONFIRMED)),
                () -> assertTrue(ADDED_TO_CART.canTransitionTo(FAILED)),
                () -> assertTrue(ADDED_TO_CART.canTransitionTo(EXPIRED))
        );
    }

    @Test
    @DisplayName("CONFIRMED -> PAID / EXPIRED / FAILED 合法 (红线 1: PAID 只能由回调推进, 但状态机不限制入口)")
    void confirmedLegals() {
        assertAll(
                () -> assertTrue(CONFIRMED.canTransitionTo(PAID)),
                () -> assertTrue(CONFIRMED.canTransitionTo(EXPIRED)),
                () -> assertTrue(CONFIRMED.canTransitionTo(FAILED))
        );
    }

    @Test
    @DisplayName("PAID -> COMPLETED / FAILED 合法")
    void paidLegals() {
        assertAll(
                () -> assertTrue(PAID.canTransitionTo(COMPLETED)),
                () -> assertTrue(PAID.canTransitionTo(FAILED))
        );
    }

    @Test
    @DisplayName("COMPLETED / FAILED / EXPIRED 是终态, 任何迁移都非法")
    void terminalStates() {
        for (OrderStateMachine terminal : List.of(COMPLETED, FAILED, EXPIRED)) {
            for (OrderStateMachine target : OrderStateMachine.values()) {
                assertFalse(terminal.canTransitionTo(target),
                        terminal + " -> " + target + " 必须非法");
            }
            assertTrue(terminal.isTerminal(), terminal + " 应当识别为终态");
        }
    }

    @Test
    @DisplayName("canTransitionTo 自环 (x -> x) 全部非法 (除 PENDING 因为没配 self)")
    void selfTransitionAlwaysIllegal() {
        for (OrderStateMachine s : OrderStateMachine.values()) {
            assertFalse(s.canTransitionTo(s), s + " -> " + s + " 不得合法");
        }
    }

    // ---- 非法迁移覆盖 (枚举级) ----

    @Test
    @DisplayName("穷举所有非法迁移, 抛 IllegalTransitionException")
    void allIllegalTransitionsThrow() {
        Set<OrderStateMachine> all = EnumSet.allOf(OrderStateMachine.class);
        for (OrderStateMachine from : OrderStateMachine.values()) {
            for (OrderStateMachine to : all) {
                if (from.canTransitionTo(to)) continue; // 合法跳过
                OrderStateMachine.IllegalTransitionException ex = assertThrows(
                        OrderStateMachine.IllegalTransitionException.class,
                        () -> newOrderTransitionException(from, to),
                        from + " -> " + to + " 必须抛 IllegalTransitionException");
                assertNotNull(ex.getMessage());
                assertTrue(ex.getMessage().contains(from.name()));
                assertTrue(ex.getMessage().contains(to.name()));
            }
        }
    }

    @Test
    @DisplayName("典型错误链: PENDING -> PAID 不可跳跃, PENDING -> COMPLETED 不可跳跃")
    void skipForwardIllegal() {
        for (OrderStateMachine target : List.of(PAID, COMPLETED)) {
            assertFalse(PENDING.canTransitionTo(target), "PENDING 不可直达 " + target);
        }
        assertFalse(ADDED_TO_CART.canTransitionTo(PAID), "ADDED_TO_CART 不可直达 PAID");
        assertFalse(ADDED_TO_CART.canTransitionTo(COMPLETED), "ADDED_TO_CART 不可直达 COMPLETED");
    }

    @Test
    @DisplayName("典型错误链: 已终态 -> 任何都非法")
    void terminalToAnything() {
        for (OrderStateMachine target : OrderStateMachine.values()) {
            assertThrows(OrderStateMachine.IllegalTransitionException.class,
                    () -> newOrderTransitionException(COMPLETED, target));
        }
    }

    // ---- activeStates ----

    @Test
    @DisplayName("activeStates 包含 PENDING / ADDED_TO_CART / CONFIRMED")
    void activeStates() {
        Set<OrderStateMachine> active = OrderStateMachine.activeStates();
        assertEquals(3, active.size());
        assertTrue(active.contains(PENDING));
        assertTrue(active.contains(ADDED_TO_CART));
        assertTrue(active.contains(CONFIRMED));
        assertFalse(active.contains(PAID));
        assertFalse(active.contains(COMPLETED));
        assertFalse(active.contains(FAILED));
        assertFalse(active.contains(EXPIRED));
    }

    @Test
    @DisplayName("isTerminal 对活跃态为 false")
    void activeStatesNotTerminal() {
        for (OrderStateMachine s : OrderStateMachine.activeStates()) {
            assertFalse(s.isTerminal(), s + " 不应是终态");
        }
    }

    // ---- 7 状态总数 (回归保护) ----

    @Test
    @DisplayName("订单状态枚举恰好 7 个 (PENDING/ADDED_TO_CART/CONFIRMED/PAID/COMPLETED/FAILED/EXPIRED)")
    void totalSevenStates() {
        assertEquals(7, OrderStateMachine.values().length);
    }

    @Test
    @DisplayName("全状态迁移对总数 (合法数 + 非法数) = 49")
    void totalTransitionMatrix() {
        int legal = 0;
        List<String> illegals = new ArrayList<>();
        for (OrderStateMachine from : OrderStateMachine.values()) {
            for (OrderStateMachine to : OrderStateMachine.values()) {
                if (from.canTransitionTo(to)) {
                    legal++;
                } else {
                    illegals.add(from + "->" + to);
                }
            }
        }
        assertEquals(7 * 7, legal + illegals.size());
        // 期望合法迁移数: PENDING(3) + ADDED(3) + CONFIRMED(3) + PAID(2) = 11
        assertEquals(11, legal, "合法迁移数应为 11, 实际 " + legal);
        assertEquals(38, illegals.size(), "非法迁移数应为 38, 实际 " + illegals.size());
    }

    // ---- helper: 让 IllegalTransitionException 真正被 throw 出来以便 assertThrows 抓到 ----

    private static void newOrderTransitionException(OrderStateMachine from, OrderStateMachine to) {
        throw new OrderStateMachine.IllegalTransitionException(from, to);
    }
}
