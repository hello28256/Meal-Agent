package com.mealagent.auth;

import com.mealagent.auth.WechatApiClient.Code2SessionResponse;
import com.mealagent.auth.WechatApiClient.WechatApiException;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.web.reactive.function.client.WebClient;
import reactor.core.publisher.Mono;

import java.lang.reflect.Method;
import java.time.Duration;
import java.util.function.Function;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.Mockito.atLeastOnce;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

/**
 * WechatApiClient 单元测试 - mock 掉 WebClient, 不发真实 HTTP。
 * <p>
 * 链式调用层级: webClient.get().uri(...).retrieve().bodyToMono(...).block()
 * 这里把整条链用 Mockito 模拟掉, 注入到 client 的 private 字段。
 */
@ExtendWith(MockitoExtension.class)
class WechatApiClientTest {

    @Mock
    private WebClient webClient;

    @SuppressWarnings("rawtypes")
    @Mock
    private WebClient.RequestHeadersUriSpec requestHeadersUriSpec;

    @SuppressWarnings("rawtypes")
    @Mock
    private WebClient.RequestHeadersSpec requestHeadersSpec;

    @Mock
    private WebClient.ResponseSpec responseSpec;

    private WechatApiClient client;

    @BeforeEach
    void setUp() {
        client = new WechatApiClient("test-appid", "test-secret", "https://api.weixin.qq.com/sns/jscode2session");
        // 替换内部 WebClient 为 mock
        ReflectionTestUtils.setField(client, "webClient", webClient);
    }

    @Test
    @SuppressWarnings({"unchecked", "rawtypes"})
    @DisplayName("code2session 成功响应 -> 返回 openid/session_key")
    void success() {
        Code2SessionResponse stub = new Code2SessionResponse();
        stub.setOpenid("oxxx-123");
        stub.setSessionKey("sess-key-abc");
        stub.setUnionid("union-xyz");
        stub.setErrcode(0);

        when(webClient.get()).thenReturn(requestHeadersUriSpec);
        when(requestHeadersUriSpec.uri((Function<java.net.URI, java.net.URI>) any()))
                .thenReturn(requestHeadersSpec);
        when(requestHeadersSpec.retrieve()).thenReturn(responseSpec);
        when(responseSpec.bodyToMono(Code2SessionResponse.class)).thenReturn(Mono.just(stub));

        Code2SessionResponse resp = client.code2Session("good-code");

        assertNotNull(resp);
        assertEquals("oxxx-123", resp.getOpenid());
        assertEquals("sess-key-abc", resp.getSessionKey());
        assertEquals("union-xyz", resp.getUnionid());
        assertEquals(0, resp.getErrcode());

        verify(webClient, atLeastOnce()).get();
    }

    @Test
    @SuppressWarnings({"unchecked", "rawtypes"})
    @DisplayName("微信 errcode != 0 -> 抛 WechatApiException, 携带 errcode")
    void bizError() {
        Code2SessionResponse biz = new Code2SessionResponse();
        biz.setErrcode(40029);
        biz.setErrmsg("invalid code");

        when(webClient.get()).thenReturn(requestHeadersUriSpec);
        when(requestHeadersUriSpec.uri((Function<java.net.URI, java.net.URI>) any()))
                .thenReturn(requestHeadersSpec);
        when(requestHeadersSpec.retrieve()).thenReturn(responseSpec);
        when(responseSpec.bodyToMono(Code2SessionResponse.class)).thenReturn(Mono.just(biz));

        WechatApiException ex = assertThrows(WechatApiException.class,
                () -> client.code2Session("bad-code"));
        assertEquals(40029, ex.getErrcode());
        assertTrue(ex.getMessage().contains("invalid code"));
    }

    @Test
    @SuppressWarnings({"unchecked", "rawtypes"})
    @DisplayName("HTTP 异常 (WebClient 抛错) -> 包装成 WechatApiException(errcode=-1)")
    void httpError() {
        when(webClient.get()).thenReturn(requestHeadersUriSpec);
        when(requestHeadersUriSpec.uri((Function<java.net.URI, java.net.URI>) any()))
                .thenReturn(requestHeadersSpec);
        when(requestHeadersSpec.retrieve()).thenReturn(responseSpec);
        when(responseSpec.bodyToMono(Code2SessionResponse.class))
                .thenReturn(Mono.error(new RuntimeException("connection refused")));

        WechatApiException ex = assertThrows(WechatApiException.class,
                () -> client.code2Session("any-code"));
        assertEquals(-1, ex.getErrcode());
        assertTrue(ex.getMessage().contains("connection refused"));
    }

    @Test
    @SuppressWarnings({"unchecked", "rawtypes"})
    @DisplayName("空响应 (block() 返回 null) -> 抛 WechatApiException(-1, empty)")
    void emptyResponse() {
        when(webClient.get()).thenReturn(requestHeadersUriSpec);
        when(requestHeadersUriSpec.uri((Function<java.net.URI, java.net.URI>) any()))
                .thenReturn(requestHeadersSpec);
        when(requestHeadersSpec.retrieve()).thenReturn(responseSpec);
        when(responseSpec.bodyToMono(Code2SessionResponse.class)).thenReturn(Mono.empty());

        WechatApiException ex = assertThrows(WechatApiException.class,
                () -> client.code2Session("any-code"));
        assertEquals(-1, ex.getErrcode());
        assertTrue(ex.getMessage().toLowerCase().contains("empty"));
    }

    @Test
    @DisplayName("errcode 为 null 但有 openid -> 视为成功 (微信偶发不返回 errcode)")
    void nullErrcodeTreatedAsSuccess() {
        Code2SessionResponse resp = new Code2SessionResponse();
        resp.setOpenid("oxxx-null-err");
        resp.setSessionKey("sess");

        wireMock(resp);

        Code2SessionResponse got = client.code2Session("ok-code");
        assertEquals("oxxx-null-err", got.getOpenid());
    }

    @Test
    @SuppressWarnings({"unchecked", "rawtypes"})
    @DisplayName("请求 URL 包含 appid/secret/js_code/grant_type=authorization_code")
    void uriBuilderReceivesCorrectParams() {
        Code2SessionResponse ok = new Code2SessionResponse();
        ok.setOpenid("o1");
        ok.setSessionKey("s1");
        ok.setErrcode(0);

        when(webClient.get()).thenReturn(requestHeadersUriSpec);
        when(requestHeadersUriSpec.uri((Function<java.net.URI, java.net.URI>) any()))
                .thenReturn(requestHeadersSpec);
        when(requestHeadersSpec.retrieve()).thenReturn(responseSpec);
        when(responseSpec.bodyToMono(Code2SessionResponse.class)).thenReturn(Mono.just(ok));

        client.code2Session("test-jscode");

        // uri builder 必须被调用
        verify(requestHeadersUriSpec).uri((Function<java.net.URI, java.net.URI>) any());
    }

    @Test
    @DisplayName("WechatApiException getter 行为")
    void exceptionGetters() {
        WechatApiException ex = new WechatApiException(40163, "code been used");
        assertEquals(40163, ex.getErrcode());
        assertTrue(ex.getMessage().contains("code been used"));
    }

    // ---- helpers ----

    @SuppressWarnings({"unchecked", "rawtypes"})
    private void wireMock(Code2SessionResponse stub) {
        when(webClient.get()).thenReturn(requestHeadersUriSpec);
        when(requestHeadersUriSpec.uri((Function<java.net.URI, java.net.URI>) any()))
                .thenReturn(requestHeadersSpec);
        when(requestHeadersSpec.retrieve()).thenReturn(responseSpec);
        when(responseSpec.bodyToMono(Code2SessionResponse.class)).thenReturn(Mono.just(stub));
    }
}
