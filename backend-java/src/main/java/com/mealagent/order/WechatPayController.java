package com.mealagent.order;

import com.mealagent.common.ApiResponse;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.web.bind.annotation.*;

import java.util.Map;

/**
 * 微信支付 "唤起" 接口 (红线 1: 永远只"唤起", 不"代扣")。
 * 路由: POST /api/v1/orders/{id}/pay
 * <p>
 * 阶段 3.5.1 实现: 用 mock 替代真实 SDK, 后续阶段 4 接入 wechatpay-java 0.2.x。
 * 真实 SDK 接入步骤:
 *   1. 注入 com.wechat.pay.java.core.RSAAutoCertificateConfig
 *   2. 构建 JsapiClient / AppClient
 *   3. 创建预支付单 → 返回 prepay_id → 前端用 wx.requestPayment 唤起
 *   4. NotifyUrl 配置成 PaymentCallbackController 的 /api/v1/orders/pay/callback
 */
@Slf4j
@RestController
@RequestMapping("/api/v1/orders")
@RequiredArgsConstructor
public class WechatPayController {

    private final OrderService orderService;

    /**
     * 唤起微信支付。
     * 真实实现: 调 wechatpay-java 创建预支付单, 返回 prepay_id + 签名给前端。
     * 当前: 返回 mock prepay_id, 业务侧把订单状态推到 CONFIRMED, 真实 PAID 等回调。
     */
    @PostMapping("/{id}/pay")
    public ApiResponse<Map<String, Object>> invokePay(@RequestHeader("X-User-Id") Long userId,
                                                      @PathVariable Long id) {
        // 先确认订单归属 (越权保护)
        Order order = orderService.get(id, userId);

        // mock prepay_id (TODO 阶段 4 接 wechatpay-java 0.2.x)
        String mockPrepayId = "mock_prepay_" + order.getId() + "_" + System.currentTimeMillis();
        orderService.transition(id, userId, OrderStateMachine.CONFIRMED, o -> o.setWxPrepayId(mockPrepayId));

        log.info("[WECHAT-PAY] invoke pay orderId={} prepayId={} (mock)", id, mockPrepayId);

        // 返回前端唤起支付所需的字段 (参考 wx.requestPayment 协议)
        return ApiResponse.ok(Map.of(
                "prepayId", mockPrepayId,
                "merchantId", "mock_merchant_id",
                "nonceStr", "5K8264ILTKCH16CQ2502SI8ZNMTM67VS",
                "timestamp", String.valueOf(System.currentTimeMillis() / 1000),
                "signType", "RSA",
                "paySign", "MOCK_SIGN",
                "package", "prepay_id=" + mockPrepayId
        ));
    }
}
