package com.mealagent.pay;

import lombok.Data;
import org.springframework.boot.context.properties.ConfigurationProperties;

/**
 * 微信支付 v3 配置 (按 ADR 0006 §1)。
 * <p>
 * 字段名严格对应 application.yml 中 {@code wechat.pay.*} 节点。
 * 证书路径 / 密钥默认从环境变量注入, 禁止硬编码。
 */
@Data
@ConfigurationProperties(prefix = "wechat.pay")
public class WechatPayProperties {

    /** 阶段 3 mock / 阶段 4 真实接入切换开关 */
    private boolean enabled = false;

    /** 公众号 / 小程序 appId (与 miniapp.appid 共用) */
    private String appId;

    /** 商户号 */
    private String mchId;

    /** 商户 API 证书序列号 */
    private String mchSerialNo;

    /** 商户私钥文件路径 (apiclient_key.pem) */
    private String privateKeyPath;

    /** APIv3 密钥 (32 字节) */
    private String apiV3Key;

    /** 支付成功回调地址 (NotifyUrl) */
    private String notifyUrl;

    /** 微信支付平台证书路径 (wechatpay_cert.pem) */
    private String certPath;
}
