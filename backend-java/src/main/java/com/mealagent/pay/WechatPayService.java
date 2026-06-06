package com.mealagent.pay;

import com.fasterxml.jackson.databind.ObjectMapper;
import lombok.extern.slf4j.Slf4j;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.lang.Nullable;
import org.springframework.stereotype.Service;

import java.math.BigDecimal;
import java.util.HashMap;
import java.util.Map;

/**
 * 微信支付 v3 业务门面 (按 ADR 0006 §1)。
 * <p>
 * 三个核心方法 (透明分发到 {@link WechatPayGateway} 或本地 mock):
 *   - {@link #createJsapiOrder} : 统一下单
 *   - {@link #parseAndVerifyCallback} : 回调验签 + AES-256-GCM 解密
 *   - {@link #createRefund} : 退款
 * <p>
 * 真实 SDK 不直接注入, 而是经 {@link WechatPayGateway} 接口注入,
 * 避免 final SDK 类在 JDK 25 下被 Mockito inline mock-maker 拒代理。
 * <p>
 * 红线 1: 永远只"唤起"前端支付, 不代扣; 真实 PAID 由回调推进。
 */
@Slf4j
@Service
public class WechatPayService {

    /** 真实 SDK 网关 (enabled=false 时为 null, 走 mock 分支) */
    @Nullable
    private final WechatPayGateway gateway;

    private final ObjectMapper objectMapper;

    @Autowired
    public WechatPayService(ObjectMapper objectMapper,
                            @Nullable WechatPayGateway gateway) {
        this.objectMapper = objectMapper;
        this.gateway = gateway;
    }

    private boolean sdkEnabled() {
        return gateway != null;
    }

    // ============== 1. 统一下单 (JSAPI) ==============

    /**
     * 创建 JSAPI 预支付订单, 返回前端 {@code wx.requestPayment} 所需的 6 个字段。
     */
    public Map<String, String> createJsapiOrder(String openId,
                                                String outTradeNo,
                                                BigDecimal totalYuan,
                                                String description,
                                                String attach) {
        if (totalYuan == null || totalYuan.signum() <= 0) {
            throw new IllegalArgumentException("金额必须 > 0: " + totalYuan);
        }
        if (!sdkEnabled()) {
            return mockJsapiOrder(outTradeNo);
        }
        return gateway.createJsapiOrder(openId, outTradeNo, totalYuan, description, attach);
    }

    private Map<String, String> mockJsapiOrder(String outTradeNo) {
        String prepayId = "mock_prepay_" + outTradeNo;
        Map<String, String> map = new HashMap<>();
        map.put("appId", "mock_app_id");
        map.put("timeStamp", String.valueOf(System.currentTimeMillis() / 1000));
        map.put("nonceStr", "MOCK_NONCE_" + System.nanoTime());
        map.put("package", "prepay_id=" + prepayId);
        map.put("signType", "RSA");
        map.put("paySign", "MOCK_SIGN_" + prepayId);
        log.info("[WECHAT-PAY] mock jsapi order outTradeNo={} prepayId={}", outTradeNo, prepayId);
        return map;
    }

    // ============== 2. 回调验签 + 解密 ==============

    public DecryptedCallback parseAndVerifyCallback(String serial,
                                                    String signature,
                                                    String timestamp,
                                                    String nonce,
                                                    String body) {
        if (!sdkEnabled()) {
            return parseMockCallback(body);
        }
        return gateway.parseAndVerifyCallback(serial, signature, timestamp, nonce, body);
    }

    @SuppressWarnings("unchecked")
    private DecryptedCallback parseMockCallback(String body) {
        try {
            Map<String, Object> map = objectMapper.readValue(body, Map.class);
            return new DecryptedCallback(
                    str(map, "outTradeNo"),
                    str(map, "transactionId"),
                    str(map, "openid"),
                    str(map, "tradeState"),
                    str(map, "attach")
            );
        } catch (Exception e) {
            throw new IllegalArgumentException("mock 回调 body 解析失败: " + body, e);
        }
    }

    // ============== 3. 退款 ==============

    public String createRefund(String outTradeNo,
                               String outRefundNo,
                               BigDecimal refundYuan,
                               String reason) {
        if (!sdkEnabled()) {
            log.info("[WECHAT-PAY] mock refund outTradeNo={} outRefundNo={} amountYuan={}",
                    outTradeNo, outRefundNo, refundYuan);
            return "mock_refund_" + outRefundNo;
        }
        return gateway.createRefund(outTradeNo, outRefundNo, refundYuan, reason);
    }

    // ============== 工具 ==============

    private static String str(Map<String, Object> m, String k) {
        Object v = m == null ? null : m.get(k);
        return v == null ? null : v.toString();
    }

    /**
     * 回调解密后的最小必要字段 (业务侧只关心这几个)。
     */
    public record DecryptedCallback(
            String outTradeNo,
            String transactionId,
            String openid,
            String tradeState,
            String attach
    ) {
        public static DecryptedCallback fromJson(ObjectMapper m, String json) {
            try {
                Map<String, Object> map = m.readValue(json, Map.class);
                return new DecryptedCallback(
                        str(map, "out_trade_no"),
                        str(map, "transaction_id"),
                        str(map, "openid"),
                        str(map, "trade_state"),
                        str(map, "attach")
                );
            } catch (Exception e) {
                throw new IllegalArgumentException("decrypted payload 解析失败: " + json, e);
            }
        }

        private static String str(Map<String, Object> m, String k) {
            Object v = m == null ? null : m.get(k);
            return v == null ? null : v.toString();
        }
    }
}
