package com.mealagent.pay;

import com.mealagent.common.ApiResponse;
import com.mealagent.order.OrderService;
import com.mealagent.subscription.SubscriptionService;
import jakarta.servlet.http.HttpServletRequest;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.web.bind.annotation.*;

import java.util.Map;

/**
 * 微信支付成功回调 (NotifyUrl), 路由: POST /api/v1/orders/pay/callback
 * <p>
 * 关键流程 (红线 1):
 *   1. 读取 Wechatpay-Serial / -Signature / -Timestamp / -Nonce 头
 *   2. 调 WechatPayService.parseAndVerifyCallback 验签 + AES-256-GCM 解密
 *   3. 校验订单存在 + 状态合法 (CONFIRMED -> PAID)
 *   4. 调 OrderService.markPaidByCallback 推进 PAID (唯一入口)
 *   5. 推订阅消息 PAID
 *   6. 返回 SUCCESS ACK (微信要求加密, 此处先明文 ACK)
 * <p>
 * 微信重试策略: 4xx/5xx 会重试 8 次 (4h 内); 业务侧要保证幂等。
 * 幂等: OrderService.markPaidByCallback 内部已通过 transactionId 去重 + 状态机校验。
 */
@Slf4j
@RestController
@RequestMapping("/api/v1/orders/pay")
@RequiredArgsConstructor
public class PaymentCallbackController {

    private final WechatPayService wechatPayService;
    private final OrderService orderService;
    private final SubscriptionService subscriptionService;

    @PostMapping("/callback")
    public Map<String, Object> callback(@RequestHeader(value = "Wechatpay-Serial", required = false) String serial,
                                        @RequestHeader(value = "Wechatpay-Signature", required = false) String signature,
                                        @RequestHeader(value = "Wechatpay-Timestamp", required = false) String timestamp,
                                        @RequestHeader(value = "Wechatpay-Nonce", required = false) String nonce,
                                        @RequestBody String body) {
        log.info("[WECHAT-PAY] callback received serial={} ts={}", serial, timestamp);

        WechatPayService.DecryptedCallback payload;
        try {
            payload = wechatPayService.parseAndVerifyCallback(serial, signature, timestamp, nonce, body);
        } catch (IllegalArgumentException e) {
            // 验签失败 — 4xx 让微信重试
            log.warn("[WECHAT-PAY] callback verify failed reason={}", e.getMessage());
            return Map.of("code", "FAIL", "message", e.getMessage());
        }

        if (payload.outTradeNo() == null || !payload.outTradeNo().matches("\\d+")) {
            log.warn("[WECHAT-PAY] callback missing/invalid outTradeNo payload={}", payload);
            return Map.of("code", "FAIL", "message", "out_trade_no invalid");
        }

        Long orderId = Long.valueOf(payload.outTradeNo());
        // 只有 SUCCESS 才推进 PAID; REFUND / NOTPAY 等状态忽略
        if (!"SUCCESS".equalsIgnoreCase(payload.tradeState())) {
            log.info("[WECHAT-PAY] callback non-success tradeState={} orderId={}", payload.tradeState(), orderId);
            return Map.of("code", "SUCCESS", "message", "已接收");
        }

        try {
            OrderService.PaidResult result = orderService.markPaidByCallback(orderId, payload.transactionId());
            // 推订阅消息 (PA 后)
            subscriptionService.pushOrderEvent(result.userId(), orderId, SubscriptionService.EVT_PAID);
            log.info("[WECHAT-PAY] callback order PAID orderId={} txId={}", orderId, payload.transactionId());
        } catch (OrderService.OrderNotFoundException e) {
            log.error("[WECHAT-PAY] callback order not found orderId={}", orderId);
            return Map.of("code", "FAIL", "message", "order not found");
        } catch (com.mealagent.order.OrderStateMachine.IllegalTransitionException e) {
            // 重复回调 / 状态已非 CONFIRMED — 幂等成功
            log.warn("[WECHAT-PAY] duplicate or invalid state orderId={} reason={}", orderId, e.getMessage());
        } catch (Exception e) {
            log.error("[WECHAT-PAY] callback processing error orderId={}", orderId, e);
            // 5xx 让微信重试
            return Map.of("code", "FAIL", "message", "internal error");
        }

        return Map.of("code", "SUCCESS", "message", "成功");
    }
}
