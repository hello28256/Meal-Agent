package com.mealagent.pay;

import com.mealagent.common.ApiResponse;
import com.mealagent.order.OrderService;
import com.mealagent.subscription.SubscriptionService;
import com.fasterxml.jackson.databind.ObjectMapper;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.web.bind.annotation.*;

import java.util.Map;

/**
 * 微信退款回调 (RefundNotifyUrl), 路由: POST /api/v1/orders/refund/callback
 * <p>
 * 触发: 用户申请退款 / 7 天无理由 / 余额不足
 * <p>
 * 关键流程:
 *   1. 验签 + AES-256-GCM 解密 (同支付回调)
 *   2. 从 refund_status 判断结果 (SUCCESS / ABNORMAL / PROCESSING)
 *   3. SUCCESS → 调 OrderService.markFailedByRefund 把订单推到 REFUNDED
 *   4. 推订阅消息 "退款成功"
 * <p>
 * 注意: OrderStateMachine 当前没有 REFUNDED 子态 — 这里通过 "PAID -> FAILED" 的语义
 * 等价表达 (业务侧"这笔单子已结束, 钱已退")。如要细化可后续加 REFUNDED 子态。
 */
@Slf4j
@RestController
@RequestMapping("/api/v1/orders/refund")
@RequiredArgsConstructor
public class RefundCallbackController {

    private final WechatPayService wechatPayService;
    private final OrderService orderService;
    private final SubscriptionService subscriptionService;
    private final ObjectMapper objectMapper;

    @PostMapping("/callback")
    public Map<String, Object> callback(@RequestHeader(value = "Wechatpay-Serial", required = false) String serial,
                                        @RequestHeader(value = "Wechatpay-Signature", required = false) String signature,
                                        @RequestHeader(value = "Wechatpay-Timestamp", required = false) String timestamp,
                                        @RequestHeader(value = "Wechatpay-Nonce", required = false) String nonce,
                                        @RequestBody String body) {
        log.info("[WECHAT-REFUND] callback received serial={} ts={}", serial, timestamp);

        Map<String, Object> result;
        try {
            // 退款回调用同一个 NotificationParser (RSA + AES-256-GCM)
            WechatPayService.DecryptedCallback payload =
                    wechatPayService.parseAndVerifyCallback(serial, signature, timestamp, nonce, body);
            result = Map.of(
                    "outTradeNo", payload.outTradeNo() == null ? "" : payload.outTradeNo(),
                    "refundStatus", payload.tradeState() == null ? "" : payload.tradeState()
            );
        } catch (Exception e) {
            log.warn("[WECHAT-REFUND] callback verify failed reason={}", e.getMessage());
            return Map.of("code", "FAIL", "message", e.getMessage());
        }

        Object outTradeNoObj = result.get("outTradeNo");
        Object refundStatusObj = result.get("refundStatus");
        if (outTradeNoObj == null || outTradeNoObj.toString().isBlank()) {
            return Map.of("code", "FAIL", "message", "missing out_trade_no");
        }

        // 非 SUCCESS 视为仍在处理中, 不推进状态
        if (!"SUCCESS".equalsIgnoreCase(refundStatusObj == null ? "" : refundStatusObj.toString())) {
            log.info("[WECHAT-REFUND] non-success refundStatus={}", refundStatusObj);
            return Map.of("code", "SUCCESS", "message", "已接收");
        }

        Long orderId = Long.valueOf(outTradeNoObj.toString());
        try {
            OrderService.RefundedResult r = orderService.markFailedByRefund(orderId);
            subscriptionService.pushOrderEvent(r.userId(), orderId, SubscriptionService.EVT_REFUNDED);
            log.info("[WECHAT-REFUND] order marked REFUNDED orderId={}", orderId);
        } catch (OrderService.OrderNotFoundException e) {
            log.error("[WECHAT-REFUND] order not found orderId={}", orderId);
            return Map.of("code", "FAIL", "message", "order not found");
        } catch (com.mealagent.order.OrderStateMachine.IllegalTransitionException e) {
            // 重复回调 / 状态已非 PAID — 幂等成功
            log.warn("[WECHAT-REFUND] duplicate or invalid state orderId={} reason={}", orderId, e.getMessage());
        } catch (Exception e) {
            log.error("[WECHAT-REFUND] process error orderId={}", orderId, e);
            return Map.of("code", "FAIL", "message", "internal error");
        }

        return Map.of("code", "SUCCESS", "message", "成功");
    }
}
