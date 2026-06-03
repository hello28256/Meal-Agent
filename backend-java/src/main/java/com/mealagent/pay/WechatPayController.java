package com.mealagent.pay;

import com.mealagent.common.ApiResponse;
import com.mealagent.order.Order;
import com.mealagent.order.OrderService;
import com.mealagent.order.OrderStateMachine;
import com.mealagent.user.User;
import com.mealagent.user.UserContext;
import com.mealagent.user.UserRepository;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.security.access.prepost.PreAuthorize;
import org.springframework.web.bind.annotation.*;

import java.math.BigDecimal;
import java.util.Map;

/**
 * 微信支付 "唤起" 接口 (按 ADR 0006 §1 + 红线 1: 永远只"唤起"不"代扣")。
 * <p>
 * 路由:
 *   POST /api/v1/orders/{id}/pay
 * <p>
 * 业务流:
 *   1. 校验订单归属 (红线 3: 越权保护)
 *   2. 校验订单状态: PENDING / ADDED_TO_CART 允许唤起
 *   3. 调 WechatPayService.createJsapiOrder 拿到 JSAPI 调起参数
 *   4. 把订单推进到 CONFIRMED + 写 wx_prepay_id (回调推进 PAID, 红线 1)
 *   5. 返回前端, 前端用 wx.requestPayment 唤起
 */
@Slf4j
@RestController
@RequestMapping("/api/v1/orders")
@RequiredArgsConstructor
public class WechatPayController {

    private final OrderService orderService;
    private final WechatPayService wechatPayService;
    private final UserRepository userRepository;

    @PostMapping("/{id}/pay")
    @PreAuthorize("isAuthenticated()")
    public ApiResponse<Map<String, String>> invokePay(@PathVariable Long id) {
        Long userId = UserContext.currentUserId();
        Order order = orderService.get(id, userId);
        OrderStateMachine state = OrderStateMachine.valueOf(order.getStatus());
        // 只有待付款态能唤起 (CONFIRMED 已发起过支付, 避免重复)
        if (state != OrderStateMachine.PENDING && state != OrderStateMachine.ADDED_TO_CART) {
            return ApiResponse.error(400, "订单当前状态不可支付: " + state);
        }

        User user = userRepository.findById(userId)
                .orElseThrow(() -> new IllegalStateException("user missing: " + userId));
        String openId = user.getMiniappOpenid();
        if (openId == null || openId.isBlank()) {
            return ApiResponse.error(400, "用户未绑定小程序 openid, 无法唤起支付");
        }
        BigDecimal total = order.getTotalAmount();
        if (total == null || total.signum() <= 0) {
            return ApiResponse.error(400, "订单金额无效, 请先完成加购");
        }

        Map<String, String> payParams = wechatPayService.createJsapiOrder(
                openId,
                String.valueOf(order.getId()),
                total,
                "Meal-Agent 订单 #" + order.getId(),
                "uid=" + userId
        );

        // 推进到 CONFIRMED + 存 prepay_id (回调来后走 markPaidByCallback)
        orderService.transition(id, userId, OrderStateMachine.CONFIRMED,
                o -> o.setWxPrepayId(payParams.get("package")));

        return ApiResponse.ok(payParams);
    }
}
