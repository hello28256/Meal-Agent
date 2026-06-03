package com.mealagent.order;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.ObjectMapper;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.data.domain.Page;
import org.springframework.data.domain.Pageable;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.math.BigDecimal;
import java.time.LocalDateTime;
import java.util.List;
import java.util.Map;

/**
 * 订单服务。
 * 业务侧只能通过此服务推进状态 (红线 1: 微信回调才是 PAID 的唯一合法入口)。
 */
@Slf4j
@Service
@RequiredArgsConstructor
public class OrderService {

    private final OrderRepository orderRepository;
    private final ObjectMapper objectMapper;

    /** 创建订单 (Agent 加购前的 PENDING 状态) */
    @Transactional
    public Order create(Long userId, String merchantId, String merchantName, List<Map<String, Object>> items) {
        try {
            Order order = Order.builder()
                    .userId(userId)
                    .merchantId(merchantId)
                    .merchantName(merchantName)
                    .itemsJson(objectMapper.writeValueAsString(items))
                    .status(OrderStateMachine.PENDING.name())
                    .expireAt(LocalDateTime.now().plusMinutes(30))
                    .build();
            Order saved = orderRepository.save(order);
            log.info("[ORDER] created id={} userId={} merchantId={}", saved.getId(), userId, merchantId);
            return saved;
        } catch (JsonProcessingException e) {
            // items 序列化失败属于数据问题, 直接抛
            throw new IllegalArgumentException("invalid items json", e);
        }
    }

    /**
     * 推进状态。
     * 任何状态迁移都要先校验 {@link OrderStateMachine#canTransitionTo}。
     *
     * @param updateFn 修改回调, 用于一并更新 totalAmount / screenshotUrl / wxPrepayId 等字段
     */
    @Transactional
    public Order transition(Long orderId, Long userId, OrderStateMachine target,
                            java.util.function.Consumer<Order> updateFn) {
        Order order = orderRepository.findByIdAndUserId(orderId, userId)
                .orElseThrow(() -> new OrderNotFoundException(orderId, userId));

        OrderStateMachine from = OrderStateMachine.valueOf(order.getStatus());
        if (!from.canTransitionTo(target)) {
            throw new OrderStateMachine.IllegalTransitionException(from, target);
        }
        order.setStatus(target.name());
        if (updateFn != null) {
            updateFn.accept(order);
        }
        Order saved = orderRepository.save(order);
        log.info("[ORDER] transition id={} {} -> {}", orderId, from, target);
        return saved;
    }

    /** 便捷重载: 单纯推进状态 */
    @Transactional
    public Order transition(Long orderId, Long userId, OrderStateMachine target) {
        return transition(orderId, userId, target, null);
    }

    /** 加购成功 (Agent 上报) */
    @Transactional
    public Order markAddedToCart(Long orderId, Long userId, String screenshotUrl, BigDecimal totalAmount) {
        return transition(orderId, userId, OrderStateMachine.ADDED_TO_CART, o -> {
            o.setScreenshotUrl(screenshotUrl);
            o.setTotalAmount(totalAmount);
        });
    }

    /** 微信支付回调专用: 推进到 PAID (红线 1 唯一入口) */
    @Transactional
    public Order markPaidByWechatCallback(Long orderId, String wxTransactionId) {
        Order order = orderRepository.findById(orderId)
                .orElseThrow(() -> new OrderNotFoundException(orderId, null));
        OrderStateMachine from = OrderStateMachine.valueOf(order.getStatus());
        // 只有 CONFIRMED 状态可以 PAID (防重放)
        if (from != OrderStateMachine.CONFIRMED) {
            throw new OrderStateMachine.IllegalTransitionException(from, OrderStateMachine.PAID);
        }
        order.setStatus(OrderStateMachine.PAID.name());
        order.setWxTransactionId(wxTransactionId);
        Order saved = orderRepository.save(order);
        log.info("[ORDER] paid by wx callback id={} txId={}", orderId, wxTransactionId);
        return saved;
    }

    /** 标记完成 (用户确认收货) */
    @Transactional
    public Order markCompleted(Long orderId, Long userId) {
        return transition(orderId, userId, OrderStateMachine.COMPLETED);
    }

    /** 失败 (Agent 异常 / 用户取消) */
    @Transactional
    public Order markFailed(Long orderId, Long userId) {
        return transition(orderId, userId, OrderStateMachine.FAILED);
    }

    /** 过期 (30 分钟未支付, 定时任务调用) */
    @Transactional
    public Order markExpired(Long orderId) {
        Order order = orderRepository.findById(orderId)
                .orElseThrow(() -> new OrderNotFoundException(orderId, null));
        OrderStateMachine from = OrderStateMachine.valueOf(order.getStatus());
        if (!from.canTransitionTo(OrderStateMachine.EXPIRED)) {
            throw new OrderStateMachine.IllegalTransitionException(from, OrderStateMachine.EXPIRED);
        }
        order.setStatus(OrderStateMachine.EXPIRED.name());
        return orderRepository.save(order);
    }

    /** 扫描所有超时未支付订单, 推进到 EXPIRED */
    @Transactional
    public int scanAndExpireOverdue(LocalDateTime now) {
        List<Order> candidates = orderRepository.findExpiringOrders(
                OrderStateMachine.activeStates().stream().map(Enum::name).toList(), now);
        int count = 0;
        for (Order o : candidates) {
            try {
                markExpired(o.getId());
                count++;
            } catch (Exception e) {
                log.warn("[ORDER] expire failed id={} reason={}", o.getId(), e.getMessage());
            }
        }
        if (count > 0) {
            log.info("[ORDER] expired {} overdue orders", count);
        }
        return count;
    }

    /** 查询: 单订单 (双条件, 越权保护) */
    public Order get(Long orderId, Long userId) {
        return orderRepository.findByIdAndUserId(orderId, userId)
                .orElseThrow(() -> new OrderNotFoundException(orderId, userId));
    }

    /** 查询: 用户的全部订单 */
    public Page<Order> listByUser(Long userId, Pageable pageable) {
        return orderRepository.findByUserIdOrderByCreatedAtDesc(userId, pageable);
    }

    public static class OrderNotFoundException extends RuntimeException {
        public OrderNotFoundException(Long id, Long userId) {
            super("order not found: id=" + id + " userId=" + userId);
        }
    }
}
