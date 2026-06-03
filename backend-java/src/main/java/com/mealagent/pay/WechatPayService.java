package com.mealagent.pay;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.wechat.pay.java.core.RSAAutoCertificateConfig;
import com.wechat.pay.java.core.exception.HttpException;
import com.wechat.pay.java.core.exception.MalformedMessageException;
import com.wechat.pay.java.core.exception.ServiceException;
import com.wechat.pay.java.core.notification.Notification;
import com.wechat.pay.java.core.notification.NotificationParser;
import com.wechat.pay.java.core.notification.RequestParam;
import com.wechat.pay.java.service.payments.jsapi.JsapiClient;
import com.wechat.pay.java.service.payments.jsapi.JsapiServiceExtension;
import com.wechat.pay.java.service.payments.jsapi.model.*;
import com.wechat.pay.java.service.refund.RefundService;
import com.wechat.pay.java.service.refund.model.Amount;
import com.wechat.pay.java.service.refund.model.CreateRequest;
import com.wechat.pay.java.service.refund.model.Refund;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.stereotype.Service;

import java.math.BigDecimal;
import java.util.HashMap;
import java.util.Map;

/**
 * 微信支付 v3 业务封装 (按 ADR 0006 §1)。
 * <p>
 * 三个核心方法:
 *   - {@link #createJsapiOrder} : 统一下单 (返回前端唤起 JSAPI 所需字段)
 *   - {@link #parseAndVerifyCallback} : 回调验签 + AES-256-GCM 解密
 *   - {@link #createRefund} : 退款
 * <p>
 * 真实 SDK 通过 ObjectProvider 注入 — enabled=false 时为 null, 走 mock 分支;
 * enabled=true 时 (生产) 走真实 SDK。
 * 红线 1: 永远只"唤起"前端支付, 不代扣; 真实 PAID 由回调推进。
 */
@Slf4j
@Service
@RequiredArgsConstructor
public class WechatPayService {

    private final ObjectProvider<RSAAutoCertificateConfig> rsaConfigProvider;
    private final ObjectProvider<NotificationParser> notificationParserProvider;
    private final ObjectMapper objectMapper;

    // ============== 1. 统一下单 (JSAPI) ==============

    /**
     * 创建 JSAPI 预支付订单, 返回前端 {@code wx.requestPayment} 所需的 6 个字段。
     *
     * @param openId     用户 openid (由前端 wx.login 拿到的 code 换出)
     * @param outTradeNo 业务订单号 (order.id 即可, 幂等键)
     * @param totalYuan  订单金额 (元, > 0)
     * @param description 商品描述 (展示在支付页)
     * @param attach     附加数据 (回调原样回传, 限 127 字符)
     * @return JSAPI 调起参数: {appId, timeStamp, nonceStr, package, signType, paySign}
     */
    public Map<String, String> createJsapiOrder(String openId,
                                                String outTradeNo,
                                                BigDecimal totalYuan,
                                                String description,
                                                String attach) {
        if (totalYuan == null || totalYuan.signum() <= 0) {
            throw new IllegalArgumentException("金额必须 > 0: " + totalYuan);
        }
        // mock 模式
        if (rsaConfigProvider.getIfAvailable() == null) {
            return mockJsapiOrder(outTradeNo);
        }

        try {
            JsapiServiceExtension service = new JsapiServiceExtension.Builder()
                    .config(rsaConfigProvider.getObject())
                    .build();

            PrepayRequest request = new PrepayRequest();
            Amount amount = new Amount();
            // v3 API 单位是分
            amount.setTotal(totalYuan.multiply(BigDecimal.valueOf(100)).intValue());
            amount.setCurrency("CNY");
            request.setAmount(amount);
            request.setOutTradeNo(outTradeNo);
            request.setDescription(description);
            request.setAttach(attach);
            request.setNotifyUrl(loadNotifyUrl());
            Payer payer = new Payer();
            payer.setOpenid(openId);
            request.setPayer(payer);

            PrepayResponse response = service.prepayWithRequestPayment(request);

            Map<String, String> result = new HashMap<>();
            result.put("appId", loadAppId());
            result.put("timeStamp", response.getTimeStamp());
            result.put("nonceStr", response.getNonceStr());
            result.put("package", response.getPackageVal());
            result.put("signType", "RSA");
            result.put("paySign", response.getPaySign());
            log.info("[WECHAT-PAY] create jsapi order outTradeNo={} amountYuan={}", outTradeNo, totalYuan);
            return result;
        } catch (Exception e) {
            log.error("[WECHAT-PAY] create jsapi order failed outTradeNo={}", outTradeNo, e);
            throw new IllegalStateException("微信下单失败: " + e.getMessage(), e);
        }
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

    /**
     * 解析并验证微信支付回调。
     *
     * @param serial    Wechatpay-Serial 头
     * @param signature Wechatpay-Signature 头
     * @param timestamp Wechatpay-Timestamp 头
     * @param nonce     Wechatpay-Nonce 头
     * @param body      POST body (JSON)
     * @return 解密后的资源对象 (含 out_trade_no / transaction_id)
     */
    public DecryptedCallback parseAndVerifyCallback(String serial,
                                                    String signature,
                                                    String timestamp,
                                                    String nonce,
                                                    String body) {
        NotificationParser parser = notificationParserProvider.getIfAvailable();
        // mock 模式: 直接把 body 当成解密结果反序列化
        if (parser == null) {
            return parseMockCallback(body);
        }

        try {
            RequestParam param = new RequestParam.Builder()
                    .serialNumber(serial)
                    .signature(signature)
                    .timestamp(timestamp)
                    .nonce(nonce)
                    .body(body)
                    .build();
            Notification notification = parser.parse(param);
            String decrypted = notification.getDecryptData();
            log.info("[WECHAT-PAY] callback verified outTradeNo={}", notification.getOutTradeNo());
            return DecryptedCallback.fromJson(objectMapper, decrypted);
        } catch (MalformedMessageException e) {
            // 验签失败 — 微信要求返回 4xx 让其重试, 此处抛业务异常由 Controller 转为 401
            log.error("[WECHAT-PAY] callback signature invalid reason={}", e.getMessage());
            throw new IllegalArgumentException("微信回调验签失败", e);
        } catch (Exception e) {
            log.error("[WECHAT-PAY] callback parse error reason={}", e.getMessage(), e);
            throw new IllegalStateException("微信回调处理失败", e);
        }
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

    /**
     * 发起退款 (异步, 真正完成要看退款回调)。
     * <p>
     * 7 天无理由 / 剩余天数按比例 (ADR 0006 §3)。
     */
    public String createRefund(String outTradeNo,
                               String outRefundNo,
                               BigDecimal refundYuan,
                               String reason) {
        if (rsaConfigProvider.getIfAvailable() == null) {
            log.info("[WECHAT-PAY] mock refund outTradeNo={} outRefundNo={} amountYuan={}",
                    outTradeNo, outRefundNo, refundYuan);
            return "mock_refund_" + outRefundNo;
        }
        try {
            RefundService service = new RefundService.Builder()
                    .config(rsaConfigProvider.getObject())
                    .build();
            CreateRequest request = new CreateRequest();
            request.setOutTradeNo(outTradeNo);
            request.setOutRefundNo(outRefundNo);
            request.setReason(reason == null ? "用户申请退款" : reason);
            request.setNotifyUrl(loadRefundNotifyUrl());

            Amount amount = new Amount();
            amount.setRefund(refundYuan.multiply(BigDecimal.valueOf(100)).intValue());
            amount.setTotal(refundYuan.multiply(BigDecimal.valueOf(100)).intValue());
            amount.setCurrency("CNY");
            request.setAmount(amount);

            Refund refund = service.create(request);
            log.info("[WECHAT-PAY] refund created outTradeNo={} refundId={}", outTradeNo, refund.getRefundId());
            return refund.getRefundId();
        } catch (HttpException | ServiceException e) {
            log.error("[WECHAT-PAY] refund failed outTradeNo={} reason={}", outTradeNo, e.getMessage(), e);
            throw new IllegalStateException("微信退款失败: " + e.getMessage(), e);
        }
    }

    // ============== 工具 ==============

    private String loadAppId() {
        // appId 也可走 wechat.miniapp.appid — 此处优先 pay.appId
        return System.getProperty("wechat.pay.appId", "");
    }

    private String loadNotifyUrl() {
        return System.getProperty("wechat.pay.notifyUrl", "");
    }

    private String loadRefundNotifyUrl() {
        return System.getProperty("wechat.pay.refundNotifyUrl", "");
    }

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
