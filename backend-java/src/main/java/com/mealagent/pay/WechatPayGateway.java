package com.mealagent.pay;

import java.math.BigDecimal;

/**
 * 微信支付 v3 SDK 抽象接口 (按 ADR 0006 §1)。
 * <p>
 * 真实实现 {@link WechatPayGatewayImpl} 在 {@code wechat.pay.enabled=true} 时由 Spring 注入;
 * mock 模式下整个 Bean 不创建, {@link WechatPayService} 走本地 mock 分支。
 * <p>
 * 抽这层接口的目的: 让 {@link WechatPayService} 不直接依赖 {@code com.wechat.pay.java.*},
 * 这些类在 JDK 25 下 Mockito inline mock-maker 无法代理。
 * <p>
 * 红线 1: 本接口的所有方法都只"唤起"或"接收回调", 不直接代扣。
 */
public interface WechatPayGateway {

    /**
     * 统一下单: 返回前端 {@code wx.requestPayment} 所需的 6 字段。
     */
    java.util.Map<String, String> createJsapiOrder(String openId, String outTradeNo,
                                                   BigDecimal totalYuan,
                                                   String description, String attach);

    /**
     * 解析并验证微信支付回调 (支付/退款共用)。
     */
    WechatPayService.DecryptedCallback parseAndVerifyCallback(String serial, String signature,
                                                              String timestamp, String nonce, String body);

    /**
     * 发起退款 (异步, 真正完成看退款回调)。
     */
    String createRefund(String outTradeNo, String outRefundNo,
                        BigDecimal refundYuan, String reason);
}
