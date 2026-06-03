package com.mealagent.auth;

import com.fasterxml.jackson.annotation.JsonProperty;
import lombok.Data;
import lombok.extern.slf4j.Slf4j;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;
import org.springframework.web.reactive.function.client.WebClient;
import reactor.core.publisher.Mono;

import java.time.Duration;

/**
 * 微信小程序 code2session 客户端（按 ADR 0005 §1 + ADR 0002 §4）
 * <p>
 * 端点：GET https://api.weixin.qq.com/sns/jscode2session
 * 参数：appid / secret / js_code / grant_type=authorization_code
 * 返回：openid / session_key / unionid（仅同一开放平台下绑定的应用才会返回）
 * <p>
 * 错误码：errcode / errmsg（errcode != 0 表示失败）
 */
@Slf4j
@Component
public class WechatApiClient {

    private final WebClient webClient;
    private final String appid;
    private final String secret;

    public WechatApiClient(
            @Value("${wechat.miniapp.appid}") String appid,
            @Value("${wechat.miniapp.secret}") String secret,
            @Value("${wechat.miniapp.code2session-url:https://api.weixin.qq.com/sns/jscode2session}")
            String code2sessionUrl
    ) {
        this.appid = appid;
        this.secret = secret;
        this.webClient = WebClient.builder()
                .baseUrl(code2sessionUrl)
                .build();
    }

    /**
     * 用小程序 code 换 openid / session_key / unionid。
     *
     * @throws WechatApiException 微信端返回 errcode != 0
     */
    public Code2SessionResponse code2Session(String jsCode) {
        log.info("[DEBUG] code2session 调用: code={}", maskCode(jsCode));
        Code2SessionResponse resp = webClient.get()
                .uri(uriBuilder -> uriBuilder
                        .queryParam("appid", appid)
                        .queryParam("secret", secret)
                        .queryParam("js_code", jsCode)
                        .queryParam("grant_type", "authorization_code")
                        .build())
                .retrieve()
                .bodyToMono(Code2SessionResponse.class)
                .timeout(Duration.ofSeconds(5))
                .onErrorResume(e -> {
                    log.error("[DEBUG] code2session HTTP 错误: {}", e.getMessage());
                    return Mono.error(new WechatApiException(-1, "wechat http error: " + e.getMessage()));
                })
                .block();
        if (resp == null) {
            throw new WechatApiException(-1, "wechat empty response");
        }
        if (resp.getErrcode() != null && resp.getErrcode() != 0) {
            log.warn("[DEBUG] code2session 业务错误: errcode={}, errmsg={}",
                    resp.getErrcode(), resp.getErrmsg());
            throw new WechatApiException(resp.getErrcode(), resp.getErrmsg());
        }
        return resp;
    }

    private static String maskCode(String code) {
        if (code == null || code.length() <= 6) return "***";
        return code.substring(0, 3) + "***" + code.substring(code.length() - 3);
    }

    @Data
    public static class Code2SessionResponse {
        @JsonProperty("openid")
        private String openid;
        @JsonProperty("session_key")
        private String sessionKey;
        @JsonProperty("unionid")
        private String unionid;
        @JsonProperty("errcode")
        private Integer errcode;
        @JsonProperty("errmsg")
        private String errmsg;
    }

    public static class WechatApiException extends RuntimeException {
        private final int errcode;

        public WechatApiException(int errcode, String message) {
            super(message);
            this.errcode = errcode;
        }

        public int getErrcode() {
            return errcode;
        }
    }
}
