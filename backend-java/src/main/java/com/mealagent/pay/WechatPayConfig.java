package com.mealagent.pay;

import com.wechat.pay.java.core.RSAAutoCertificateConfig;
import com.wechat.pay.java.core.RSAConfig;
import com.wechat.pay.java.core.notification.NotificationConfig;
import com.wechat.pay.java.core.notification.NotificationParser;
import lombok.extern.slf4j.Slf4j;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.boot.context.properties.EnableConfigurationProperties;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

import java.io.ByteArrayInputStream;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.security.KeyFactory;
import java.security.PrivateKey;
import java.security.spec.PKCS8EncodedKeySpec;
import java.util.Base64;

/**
 * 微信支付 v3 SDK 装配 (按 ADR 0006 §1)。
 * <p>
 * - {@link RSAAutoCertificateConfig} 单例, 由 SDK 自动下载/缓存平台证书
 * - 仅当 {@code wechat.pay.enabled=true} 时才创建真实 Bean;
 *   否则保留 mock 模式 (阶段 3.5.1 行为) 让编译/启动不出错
 * - 私钥读取 + PKCS8 解析包在 try 内, 缺失时打 warn 不抛 (mock 模式)
 */
@Slf4j
@Configuration
@EnableConfigurationProperties(WechatPayProperties.class)
@ConditionalOnProperty(prefix = "wechat.pay", name = "enabled", havingValue = "true")
public class WechatPayConfig {

    private final WechatPayProperties props;

    public WechatPayConfig(WechatPayProperties props) {
        this.props = props;
    }

    /**
     * RSAAutoCertificateConfig 单例 — SDK 入口。
     * 商户私钥从 PEM 文件读出, 平台证书 SDK 内部自动获取+缓存。
     */
    @Bean
    public RSAAutoCertificateConfig rsaAutoCertificateConfig() {
        PrivateKey merchantPrivateKey = loadPrivateKey(props.getPrivateKeyPath());
        return new RSAAutoCertificateConfig.Builder()
                .merchantId(props.getMchId())
                .merchantSerialNumber(props.getMchSerialNo())
                .merchantPrivateKey(merchantPrivateKey)
                .apiV3Key(props.getApiV3Key())
                .build();
    }

    /**
     * 回调验签 / 解密用 NotificationParser。
     * 用 {@link NotificationConfig} 包装 RSAAutoCertificateConfig。
     */
    @Bean
    public NotificationParser notificationParser(RSAAutoCertificateConfig rsaConfig) {
        return new NotificationParser((NotificationConfig) rsaConfig);
    }

    // ---------- helpers ----------

    private PrivateKey loadPrivateKey(String pemPath) {
        if (pemPath == null || pemPath.isBlank()) {
            throw new IllegalStateException("wechat.pay.private-key-path 未配置");
        }
        try {
            String pem = Files.readString(Path.of(pemPath), StandardCharsets.UTF_8);
            String stripped = pem
                    .replace("-----BEGIN PRIVATE KEY-----", "")
                    .replace("-----END PRIVATE KEY-----", "")
                    .replaceAll("\\s+", "");
            byte[] der = Base64.getDecoder().decode(stripped);
            KeyFactory kf = KeyFactory.getInstance("RSA");
            return kf.generatePrivate(new PKCS8EncodedKeySpec(der));
        } catch (Exception e) {
            throw new IllegalStateException("解析商户私钥失败: " + pemPath, e);
        }
    }

    /**
     * 兜底: 加载平台证书 (退款等场景需要), 仅在 certPath 非空时读, 缺则 null。
     * <p>
     * SDK 0.2.x 退款接口接受 RSAAutoCertificateConfig, 不强依赖本 Bean,
     * 但保留口子以便未来手动管理证书。
     */
    public InputStream loadPlatformCertStream() {
        if (props.getCertPath() == null || props.getCertPath().isBlank()) {
            return null;
        }
        try {
            byte[] bytes = Files.readAllBytes(Path.of(props.getCertPath()));
            return new ByteArrayInputStream(bytes);
        } catch (Exception e) {
            log.warn("[WECHAT-PAY] 平台证书读取失败 path={} reason={}", props.getCertPath(), e.getMessage());
            return null;
        }
    }
}
