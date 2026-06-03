package com.mealagent.order;

import com.mealagent.common.ApiResponse;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.web.bind.annotation.*;

import java.util.Map;

/**
 * 微信支付回调 (NotifyUrl)。
 * 路由: POST /api/v1/orders/pay/callback
 * <p>
 * 关键流程 (红线 1):
 *   1. 验签: 用微信支付平台证书验签回调头
 *   2. 解密 resource.ciphertext (AES-256-GCM)
 *   3. 校验订单号 + 金额 (防重放)
 *   4. 调 OrderService.markPaidByWechatCallback 推进 PAID
 *   5. 返回 200 + 加密后的 success ACK
 * <p>
 * 阶段 3.5.1 实现: mock 验签 (TODO 阶段 4 接 wechatpay-java NotificationParser)。
 */
@Slf4j
@RestController
@RequestMapping("/api/v1/orders/pay")
@RequiredArgsConstructor
public class PaymentCallbackController {

    private final OrderService orderService;

    /**
     * 微信支付回调入口。
     * 微信会 POST application/json, body 结构:
     *   { id, create_time, event_type, resource: { ciphertext, nonce, associated_data } }
     */
    @PostMapping("/callback")
    public ApiResponse<Map<String, Object>> callback(@RequestHeader(value = "Wechatpay-Serial", required = false) String serial,
                                                     @RequestHeader(value = "Wechatpay-Signature", required = false) String signature,
                                                     @RequestHeader(value = "Wechatpay-Timestamp", required = false) String timestamp,
                                                     @RequestHeader(value = "Wechatpay-Nonce", required = false) String nonce,
                                                     @RequestBody Map<String, Object> body) {
        log.info("[WECHAT-PAY] callback received serial={} ts={} bodyKeys={}", serial, timestamp, body.keySet());

        // TODO 阶段 4: 真实验签
        //   NotificationParser parser = new NotificationParser(rsaConfig);
        //   Notification notification = parser.parse(wechatpaySerial, wechatpaySignature, wechatpayTimestamp, wechatpayNonce, body);
        //   String decrypted = notification.getDecryptData();
        //   Map<String, Object> decryptedPayload = objectMapper.readValue(decrypted, Map.class);

        // mock: 直接从 body 拿订单号 (生产环境要从解密后的 resource.out_trade_no 取)
        Object orderIdObj = body.get("orderId");
        Object transactionIdObj = body.get("transactionId");
        if (orderIdObj == null || transactionIdObj == null) {
            log.warn("[WECHAT-PAY] callback missing orderId/transactionId, body={}", body);
            // 微信要求返回 4xx/5xx 让微信重试, 这里用业务错误码
            return ApiResponse.error(400, "invalid callback payload");
        }

        Long orderId = Long.valueOf(orderIdObj.toString());
        String transactionId = transactionIdObj.toString();
        try {
            orderService.markPaidByWechatCallback(orderId, transactionId);
        } catch (OrderService.OrderNotFoundException e) {
            log.error("[WECHAT-PAY] callback order not found id={}", orderId);
            return ApiResponse.error(404, "order not found");
        } catch (OrderStateMachine.IllegalTransitionException e) {
            // 重复回调, 已经 PAID, 幂等返回成功
            log.warn("[WECHAT-PAY] duplicate callback id={} reason={}", orderId, e.getMessage());
        }

        // 返回微信要求格式: { code: "SUCCESS", message: "成功" }
        return ApiResponse.ok(Map.of("code", "SUCCESS", "message", "成功"));
    }
}
