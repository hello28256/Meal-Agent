package com.mealagent.order;

import java.util.EnumSet;
import java.util.Map;
import java.util.Set;

/**
 * 订单状态机 (ADR 0005 §5)。
 * <pre>
 *   PENDING → ADDED_TO_CART → CONFIRMED → PAID → COMPLETED
 *       ↓         ↓
 *    FAILED     EXPIRED
 * </pre>
 * <p>
 * 关键约束:
 *   - PAID 只能由 PaymentCallbackController 通过微信支付回调推进, 业务侧不直写 (红线 1)
 *   - EXPIRED 只能由 EXPIRED 扫描任务推进 (30 分钟未支付)
 *   - FAILED 是终态 (人/系统判定本单完蛋)
 */
public enum OrderStateMachine {

    PENDING,
    ADDED_TO_CART,
    CONFIRMED,
    PAID,
    COMPLETED,
    FAILED,
    EXPIRED;

    /** 状态机合法迁移图 */
    private static final Map<OrderStateMachine, Set<OrderStateMachine>> TRANSITIONS = Map.of(
            PENDING,        EnumSet.of(ADDED_TO_CART, FAILED, EXPIRED),
            ADDED_TO_CART,  EnumSet.of(CONFIRMED, FAILED, EXPIRED),
            CONFIRMED,      EnumSet.of(PAID, EXPIRED, FAILED),
            PAID,           EnumSet.of(COMPLETED, FAILED),
            COMPLETED,      EnumSet.noneOf(OrderStateMachine.class),  // 终态
            FAILED,         EnumSet.noneOf(OrderStateMachine.class),  // 终态
            EXPIRED,        EnumSet.noneOf(OrderStateMachine.class)   // 终态
    );

    /** 当前状态是否允许迁移到目标状态 */
    public boolean canTransitionTo(OrderStateMachine target) {
        return TRANSITIONS.getOrDefault(this, Set.of()).contains(target);
    }

    /** 终态判断 (COMPLETED / FAILED / EXPIRED) */
    public boolean isTerminal() {
        return TRANSITIONS.getOrDefault(this, Set.of()).isEmpty();
    }

    /** 活跃态 (可被定时任务扫描推进到 EXPIRED) */
    public static Set<OrderStateMachine> activeStates() {
        return EnumSet.of(PENDING, ADDED_TO_CART, CONFIRMED);
    }

    /** 异常码: 业务侧非法状态迁移 */
    public static class IllegalTransitionException extends RuntimeException {
        public IllegalTransitionException(OrderStateMachine from, OrderStateMachine to) {
            super("Order state illegal transition: " + from + " -> " + to);
        }
    }
}
