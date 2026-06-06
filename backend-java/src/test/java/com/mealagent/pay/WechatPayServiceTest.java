package com.mealagent.pay;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.mealagent.pay.WechatPayService.DecryptedCallback;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.junit.jupiter.MockitoExtension;

import java.math.BigDecimal;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.doThrow;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

/**
 * WechatPayService 单元测试 - mock {@link WechatPayGateway} (接口, JDK 25 可 mock)。
 * <p>
 * 红线 1: 永远只"唤起"前端支付, 不代扣. 测试只校验"返回 6 字段"不校验"是否真打了钱"。
 */
@ExtendWith(MockitoExtension.class)
class WechatPayServiceTest {

    private ObjectMapper objectMapper;
    private WechatPayService service;
    private WechatPayGateway gateway;

    @BeforeEach
    void setUp() {
        objectMapper = new ObjectMapper();
        // 默认 mock 模式: gateway=null, 走 mock 分支
        service = new WechatPayService(objectMapper, null);
    }

    /** 真实模式: gateway=mock 接口, 便于校验调用 */
    private WechatPayService newServiceReal() {
        gateway = mock(WechatPayGateway.class);
        return new WechatPayService(objectMapper, gateway);
    }

    // ============== 1. 统一下单 (mock 模式) ==============

    @Test
    @DisplayName("mock 模式 (gateway null) -> 返回 mock 6 字段")
    void createJsapiOrder_mockMode() {
        Map<String, String> result = service.createJsapiOrder(
                "oxxx-user-1",
                "order-1001",
                new BigDecimal("19.00"),
                "Meal-Agent PRO 订阅",
                "attach-info"
        );

        assertNotNull(result);
        // 6 字段必须齐全 (前端 wx.requestPayment 需要)
        assertEquals("mock_app_id", result.get("appId"));
        assertEquals("RSA", result.get("signType"));
        assertTrue(result.get("package").startsWith("prepay_id=mock_prepay_order-1001"));
        assertNotNull(result.get("timeStamp"));
        assertNotNull(result.get("nonceStr"));
        assertTrue(result.get("paySign").startsWith("MOCK_SIGN_"));
    }

    @Test
    @DisplayName("金额 <= 0 -> 抛 IllegalArgumentException (红线 #1: 拒绝代扣校验)")
    void createJsapiOrder_invalidAmount() {
        IllegalArgumentException ex1 = assertThrows(IllegalArgumentException.class,
                () -> service.createJsapiOrder("o1", "o-1", BigDecimal.ZERO, "x", "a"));
        assertTrue(ex1.getMessage().contains("金额"));

        IllegalArgumentException ex2 = assertThrows(IllegalArgumentException.class,
                () -> service.createJsapiOrder("o1", "o-1", new BigDecimal("-1.0"), "x", "a"));
        assertTrue(ex2.getMessage().contains("金额"));
    }

    @Test
    @DisplayName("真实模式 -> 调 gateway.createJsapiOrder, 6 字段全部回填")
    void createJsapiOrder_realMode() {
        WechatPayService realService = newServiceReal();
        Map<String, String> stubResult = Map.of(
                "appId", "wx-real-appid",
                "timeStamp", "1700000000",
                "nonceStr", "nonce-real",
                "package", "prepay_id=wx_real_prepay_id",
                "signType", "RSA",
                "paySign", "REAL_SIGN_xxx"
        );
        when(gateway.createJsapiOrder(eq("oxxx-real"), eq("order-real-001"),
                any(BigDecimal.class), eq("PRO 套餐"), eq("attach")))
                .thenReturn(stubResult);

        Map<String, String> result = realService.createJsapiOrder(
                "oxxx-real", "order-real-001",
                new BigDecimal("19.00"), "PRO 套餐", "attach");

        assertEquals("wx-real-appid", result.get("appId"));
        assertEquals("1700000000", result.get("timeStamp"));
        assertEquals("nonce-real", result.get("nonceStr"));
        assertEquals("prepay_id=wx_real_prepay_id", result.get("package"));
        assertEquals("RSA", result.get("signType"));
        assertEquals("REAL_SIGN_xxx", result.get("paySign"));

        verify(gateway).createJsapiOrder(eq("oxxx-real"), eq("order-real-001"),
                any(BigDecimal.class), eq("PRO 套餐"), eq("attach"));
    }

    @Test
    @DisplayName("金额单位换算: 19.00 元 = 1900 分, 0.01 元 = 1 分 (gateway 校验 6 字段已回填)")
    void createJsapiOrder_amountConversionFen() {
        WechatPayService realService = newServiceReal();
        when(gateway.createJsapiOrder(any(), any(), any(), any(), any()))
                .thenReturn(Map.of("appId", "x", "package", "p", "signType", "RSA"));

        realService.createJsapiOrder("o", "o-001", new BigDecimal("0.01"), "x", "a");
        realService.createJsapiOrder("o", "o-002", new BigDecimal("1.23"), "x", "a");
        realService.createJsapiOrder("o", "o-003", new BigDecimal("19.90"), "x", "a");

        verify(gateway).createJsapiOrder(eq("o"), eq("o-001"), eq(new BigDecimal("0.01")), any(), any());
        verify(gateway).createJsapiOrder(eq("o"), eq("o-002"), eq(new BigDecimal("1.23")), any(), any());
        verify(gateway).createJsapiOrder(eq("o"), eq("o-003"), eq(new BigDecimal("19.90")), any(), any());
    }

    // ============== 2. 回调验签 + 解密 ==============

    @Test
    @DisplayName("mock 模式回调 -> 把 body 反序列化为 DecryptedCallback")
    void parseAndVerifyCallback_mockMode() throws Exception {
        String body = "{\"outTradeNo\":\"order-1\",\"transactionId\":\"wx-tx-1\",\"openid\":\"o1\","
                + "\"tradeState\":\"SUCCESS\",\"attach\":\"a\"}";

        DecryptedCallback cb = service.parseAndVerifyCallback(
                "serial-1", "sig-1", "1700000000", "nonce-1", body);

        assertEquals("order-1", cb.outTradeNo());
        assertEquals("wx-tx-1", cb.transactionId());
        assertEquals("o1", cb.openid());
        assertEquals("SUCCESS", cb.tradeState());
        assertEquals("a", cb.attach());
    }

    @Test
    @DisplayName("真实模式回调 -> 调 gateway.parseAndVerifyCallback")
    void parseAndVerifyCallback_realMode_validSignature() throws Exception {
        WechatPayService realService = newServiceReal();
        DecryptedCallback expected = new DecryptedCallback(
                "order-real-1", "wx-tx-real", "o-real", "SUCCESS", "a");
        when(gateway.parseAndVerifyCallback("SERIAL", "SIG", "TS", "NONCE", "{}"))
                .thenReturn(expected);

        DecryptedCallback cb = realService.parseAndVerifyCallback(
                "SERIAL", "SIG", "TS", "NONCE", "{}");

        assertEquals("order-real-1", cb.outTradeNo());
        assertEquals("wx-tx-real", cb.transactionId());
        assertEquals("o-real", cb.openid());
        assertEquals("SUCCESS", cb.tradeState());
    }

    @Test
    @DisplayName("验签失败 (gateway 抛 IllegalArgumentException) -> 透传给上层")
    void parseAndVerifyCallback_signatureFailure() throws Exception {
        WechatPayService realService = newServiceReal();
        when(gateway.parseAndVerifyCallback(any(), any(), any(), any(), any()))
                .thenThrow(new IllegalArgumentException("验签失败: signature mismatch"));

        IllegalArgumentException ex = assertThrows(IllegalArgumentException.class,
                () -> realService.parseAndVerifyCallback("S", "bad-sig", "TS", "N", "{}"));
        assertTrue(ex.getMessage().contains("验签"));
    }

    @Test
    @DisplayName("非验签类异常 (gateway 抛 IllegalStateException) -> 透传")
    void parseAndVerifyCallback_otherException() throws Exception {
        WechatPayService realService = newServiceReal();
        when(gateway.parseAndVerifyCallback(any(), any(), any(), any(), any()))
                .thenThrow(new IllegalStateException("处理失败: aes decrypt failed"));

        IllegalStateException ex = assertThrows(IllegalStateException.class,
                () -> realService.parseAndVerifyCallback("S", "S", "TS", "N", "{}"));
        assertTrue(ex.getMessage().contains("处理失败"));
    }

    @Test
    @DisplayName("mock 模式 body 解析失败 -> IllegalArgumentException")
    void parseAndVerifyCallback_mockMode_badJson() {
        assertThrows(IllegalArgumentException.class,
                () -> service.parseAndVerifyCallback("S", "S", "T", "N", "{not-json"));
    }

    // ============== 3. 退款 ==============

    @Test
    @DisplayName("mock 模式退款 -> 返回 mock_refund_<id>")
    void createRefund_mockMode() {
        String refundId = service.createRefund(
                "order-1", "refund-1", new BigDecimal("19.00"), "用户申请");

        assertEquals("mock_refund_refund-1", refundId);
    }

    @Test
    @DisplayName("真实模式退款 -> 调 gateway.createRefund")
    void createRefund_realMode() throws Exception {
        WechatPayService realService = newServiceReal();
        when(gateway.createRefund(eq("order-real-1"), eq("refund-real-1"),
                eq(new BigDecimal("19.00")), eq("用户 7 天无理由退款")))
                .thenReturn("wx-real-refund-id-123");

        String out = realService.createRefund(
                "order-real-1", "refund-real-1",
                new BigDecimal("19.00"), "用户 7 天无理由退款");

        assertEquals("wx-real-refund-id-123", out);
    }

    @Test
    @DisplayName("退款 reason 为 null -> mock 模式不抛 (真实模式也透传给 gateway)")
    void createRefund_nullReasonUsesDefault() {
        assertEquals("mock_refund_refund-2",
                service.createRefund("o", "refund-2", new BigDecimal("5.00"), null));
    }

    // ============== DecryptedCallback record 测试 ==============

    @Test
    @DisplayName("DecryptedCallback.fromJson: 标准 JSON 字段映射")
    void decryptedCallback_fromJson() throws Exception {
        String json = "{\"out_trade_no\":\"o-1\",\"transaction_id\":\"t-1\","
                + "\"openid\":\"o\",\"trade_state\":\"SUCCESS\",\"attach\":\"x\"}";
        DecryptedCallback cb = DecryptedCallback.fromJson(objectMapper, json);
        assertEquals("o-1", cb.outTradeNo());
        assertEquals("t-1", cb.transactionId());
        assertEquals("o", cb.openid());
        assertEquals("SUCCESS", cb.tradeState());
        assertEquals("x", cb.attach());
    }

    @Test
    @DisplayName("DecryptedCallback.fromJson: 缺字段 -> null, 不抛错")
    void decryptedCallback_fromJson_missingFields() throws Exception {
        String json = "{\"out_trade_no\":\"o-1\"}";
        DecryptedCallback cb = DecryptedCallback.fromJson(objectMapper, json);
        assertEquals("o-1", cb.outTradeNo());
        assertNull(cb.transactionId());
        assertNull(cb.openid());
    }

    @Test
    @DisplayName("DecryptedCallback.fromJson: 非法 JSON -> 抛 IllegalArgumentException")
    void decryptedCallback_fromJson_invalidJson() {
        assertThrows(IllegalArgumentException.class,
                () -> DecryptedCallback.fromJson(objectMapper, "{bad"));
    }
}
