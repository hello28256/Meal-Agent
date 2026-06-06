package com.mealagent.pay;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.wechat.pay.java.core.RSAAutoCertificateConfig;
import com.wechat.pay.java.core.exception.MalformedMessageException;
import com.wechat.pay.java.core.notification.Notification;
import com.wechat.pay.java.core.notification.NotificationParser;
import com.wechat.pay.java.core.notification.RequestParam;
import com.wechat.pay.java.service.payments.jsapi.JsapiServiceExtension;
import com.wechat.pay.java.service.payments.jsapi.model.Amount;
import com.wechat.pay.java.service.payments.jsapi.model.Payer;
import com.wechat.pay.java.service.payments.jsapi.model.PrepayRequest;
import com.wechat.pay.java.service.payments.jsapi.model.PrepayWithRequestPaymentResponse;
import com.wechat.pay.java.service.refund.RefundService;
import com.wechat.pay.java.service.refund.model.AmountReq;
import com.wechat.pay.java.service.refund.model.CreateRequest;
import com.wechat.pay.java.service.refund.model.Refund;
import lombok.extern.slf4j.Slf4j;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.stereotype.Service;

import java.math.BigDecimal;
import java.util.HashMap;
import java.util.Map;

/**
 * 真实 SDK 包装 (按 ADR 0006 §1)。
 * <p>
 * 仅当 {@code wechat.pay.enabled=true} 时由 Spring 创建, 否则 {@link WechatPayService} 走 mock 分支。
 * 抽这层的原因: SDK 类是 final / 不可 mock, 通过此层让 {@link WechatPayService} 可单测。
 */
@Slf4j
@Service
@ConditionalOnProperty(prefix = "wechat.pay", name = "enabled", havingValue = "true")
public class WechatPayGatewayImpl implements WechatPayGateway {

    private final RSAAutoCertificateConfig rsaConfig;
    private final NotificationParser notificationParser;
    private final ObjectMapper objectMapper;

    @Autowired
    public WechatPayGatewayImpl(RSAAutoCertificateConfig rsaConfig,
                                 NotificationParser notificationParser,
                                 ObjectMapper objectMapper) {
        this.rsaConfig = rsaConfig;
        this.notificationParser = notificationParser;
        this.objectMapper = objectMapper;
    }

    @Override
    public Map<String, String> createJsapiOrder(String openId, String outTradeNo,
                                                BigDecimal totalYuan, String description, String attach) {
        if (totalYuan == null || totalYuan.signum() <= 0) {
            throw new IllegalArgumentException("金额必须 > 0: " + totalYuan);
        }
        try {
            JsapiServiceExtension service = new JsapiServiceExtension.Builder()
                    .config(rsaConfig).build();

            PrepayRequest request = new PrepayRequest();
            Amount amount = new Amount();
            amount.setTotal(totalYuan.multiply(BigDecimal.valueOf(100)).intValue());
            amount.setCurrency("CNY");
            request.setAmount(amount);
            request.setOutTradeNo(outTradeNo);
            request.setDescription(description);
            request.setAttach(attach);
            request.setNotifyUrl(System.getProperty("wechat.pay.notifyUrl", ""));
            Payer payer = new Payer();
            payer.setOpenid(openId);
            request.setPayer(payer);

            PrepayWithRequestPaymentResponse response = service.prepayWithRequestPayment(request);
            Map<String, String> result = new HashMap<>();
            result.put("appId", response.getAppId());
            result.put("timeStamp", response.getTimeStamp());
            result.put("nonceStr", response.getNonceStr());
            result.put("package", response.getPackageVal());
            result.put("signType", response.getSignType() == null ? "RSA" : response.getSignType());
            result.put("paySign", response.getPaySign());
            log.info("[WECHAT-PAY] create jsapi order outTradeNo={} amountYuan={}", outTradeNo, totalYuan);
            return result;
        } catch (Exception e) {
            log.error("[WECHAT-PAY] create jsapi order failed outTradeNo={}", outTradeNo, e);
            throw new IllegalStateException("微信下单失败: " + e.getMessage(), e);
        }
    }

    @Override
    public WechatPayService.DecryptedCallback parseAndVerifyCallback(String serial, String signature,
                                                                     String timestamp, String nonce, String body) {
        try {
            RequestParam param = new RequestParam.Builder()
                    .serialNumber(serial).signature(signature)
                    .timestamp(timestamp).nonce(nonce).body(body).build();
            Notification notification = notificationParser.parse(param, Notification.class);
            String decrypted = notification.getPlaintext();
            if (decrypted == null) {
                throw new IllegalStateException("plaintext 为空");
            }
            return WechatPayService.DecryptedCallback.fromJson(objectMapper, decrypted);
        } catch (MalformedMessageException e) {
            log.error("[WECHAT-PAY] callback verify failed reason={}", e.getMessage());
            throw new IllegalArgumentException("微信回调验签失败: " + e.getMessage(), e);
        } catch (Exception e) {
            log.error("[WECHAT-PAY] callback parse error reason={}", e.getMessage(), e);
            throw new IllegalStateException("微信回调处理失败: " + e.getMessage(), e);
        }
    }

    @Override
    public String createRefund(String outTradeNo, String outRefundNo,
                               BigDecimal refundYuan, String reason) {
        try {
            RefundService service = new RefundService.Builder().config(rsaConfig).build();
            CreateRequest request = new CreateRequest();
            request.setOutTradeNo(outTradeNo);
            request.setOutRefundNo(outRefundNo);
            request.setReason(reason == null ? "用户申请退款" : reason);
            request.setNotifyUrl(System.getProperty("wechat.pay.refundNotifyUrl", ""));

            AmountReq amount = new AmountReq();
            Long fen = refundYuan.multiply(BigDecimal.valueOf(100)).longValue();
            amount.setRefund(fen);
            amount.setTotal(fen);
            amount.setCurrency("CNY");
            request.setAmount(amount);

            Refund refund = service.create(request);
            log.info("[WECHAT-PAY] refund created outTradeNo={} refundId={}", outTradeNo, refund.getRefundId());
            return refund.getRefundId();
        } catch (Exception e) {
            log.error("[WECHAT-PAY] refund failed outTradeNo={} reason={}", outTradeNo, e.getMessage(), e);
            throw new IllegalStateException("微信退款失败: " + e.getMessage(), e);
        }
    }
}
