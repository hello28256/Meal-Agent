package com.mealagent.order;

import com.mealagent.common.ApiResponse;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.data.domain.Page;
import org.springframework.data.domain.PageRequest;
import org.springframework.data.domain.Pageable;
import org.springframework.web.bind.annotation.*;

import java.util.List;
import java.util.Map;

/**
 * 订单 CRUD 接口。
 * 路由: /api/v1/orders
 * <p>
 * 红线 3 多租户隔离: 所有接口都强制校验 userId, 防止越权访问别人的订单。
 * 当前阶段 userId 由调用方传入 (X-User-Id header), 阶段 3.3.1 JWT 上线后改为 UserContext。
 */
@Slf4j
@RestController
@RequestMapping("/api/v1/orders")
@RequiredArgsConstructor
public class OrderController {

    private final OrderService orderService;

    /** POST /api/v1/orders 创建订单 (PENDING) */
    @PostMapping
    public ApiResponse<Order> create(@RequestHeader("X-User-Id") Long userId,
                                     @RequestBody CreateOrderRequest req) {
        Order order = orderService.create(userId, req.merchantId(), req.merchantName(), req.items());
        return ApiResponse.ok(order);
    }

    /** GET /api/v1/orders/{id} 查询订单 */
    @GetMapping("/{id}")
    public ApiResponse<Order> get(@RequestHeader("X-User-Id") Long userId,
                                  @PathVariable Long id) {
        return ApiResponse.ok(orderService.get(id, userId));
    }

    /** GET /api/v1/orders 分页查询 */
    @GetMapping
    public ApiResponse<Page<Order>> list(@RequestHeader("X-User-Id") Long userId,
                                         @RequestParam(defaultValue = "0") int page,
                                         @RequestParam(defaultValue = "20") int size) {
        Pageable pageable = PageRequest.of(page, Math.min(size, 100));
        return ApiResponse.ok(orderService.listByUser(userId, pageable));
    }

    /** POST /api/v1/orders/{id}/confirm 用户在购物车页确认下单 (CONFIRMED) */
    @PostMapping("/{id}/confirm")
    public ApiResponse<Order> confirm(@RequestHeader("X-User-Id") Long userId,
                                      @PathVariable Long id) {
        return ApiResponse.ok(orderService.transition(id, userId, OrderStateMachine.CONFIRMED));
    }

    /** POST /api/v1/orders/{id}/cancel 用户取消 (FAILED) */
    @PostMapping("/{id}/cancel")
    public ApiResponse<Order> cancel(@RequestHeader("X-User-Id") Long userId,
                                     @PathVariable Long id) {
        return ApiResponse.ok(orderService.markFailed(id, userId));
    }

    /**
     * Agent 上报加购成功 (从 Python 回调)。
     * 真实生产环境会走 RabbitMQ meal.result 反向队列, 此处先暴露 HTTP 端点供联调。
     */
    @PostMapping("/{id}/added-to-cart")
    public ApiResponse<Order> reportAddedToCart(@RequestHeader("X-User-Id") Long userId,
                                                @PathVariable Long id,
                                                @RequestBody AddedToCartRequest req) {
        java.math.BigDecimal amount = req.totalAmount() == null ? null : new java.math.BigDecimal(req.totalAmount());
        return ApiResponse.ok(orderService.markAddedToCart(id, userId, req.screenshotUrl(), amount));
    }

    public record CreateOrderRequest(String merchantId, String merchantName, List<Map<String, Object>> items) {}

    public record AddedToCartRequest(String screenshotUrl, String totalAmount) {}
}
