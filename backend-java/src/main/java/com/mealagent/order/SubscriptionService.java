package com.mealagent.order;

import lombok.extern.slf4j.Slf4j;
import org.springframework.stereotype.Service;

import java.util.HashMap;
import java.util.Map;

/**
 * 微信订阅消息推送服务 (ADR 0005 §5)。
 * <p>
 * 关键节点:
 *   - ADDED_TO_CART: 推 "请确认付款" (用户最该看的)
 *   - EXPIRED (30 分钟未支付): 推 "订单已过期, 请重新发起"
 *   - FAILED: 推 "加购失败, 请手动接手"
 *   - PAID: 推 "支付成功, 骑手即将配送"
 * <p>
 * 阶段 3.5.1 实现: mock 推送, 真实接入阶段 4 (用 wechatpay-java 同款 SDK / WxJava 推送接口)。
 *   文档: https://developers.weixin.qq.com/miniprogram/dev/api-backend/open-api/subscribe-message/subscribeMessage.send.html
 */
@Slf4j
@Service
public class SubscriptionService {

    /**
     * 推送订单状态变更通知。
     *
     * @param userId      接收方 (一个用户一个 openid)
     * @param orderId     订单 ID (用于跳转小程序订单详情)
     * @param eventType   事件类型 (见下方常量)
     */
    public void pushOrderEvent(Long userId, Long orderId, String eventType) {
        // mock 推送 (阶段 4 接入真实 API)
        // 真实接口: POST https://api.weixin.qq.com/cgi-bin/message/subscribe/send
        //   body: { touser, template_id, page, data: { thing1: { value }, ... } }
        Map<String, Object> payload = new HashMap<>();
        payload.put("touser", "mock_openid_for_user_" + userId);
        payload.put("template_id", templateIdForEvent(eventType));
        payload.put("page", "pages/order/detail?id=" + orderId);
        payload.put("data", buildTemplateData(eventType, orderId));

        log.info("[SUBSCRIPTION] push userId={} orderId={} event={} payloadKeys={}",
                userId, orderId, eventType, payload.keySet());
    }

    private String templateIdForEvent(String eventType) {
        // TODO 阶段 4 替换为公众平台申请的 template_id
        return switch (eventType) {
            case "ADDED_TO_CART" -> "TPL_PLZ_PAY";
            case "PAID"          -> "TPL_PAID";
            case "EXPIRED"       -> "TPL_EXPIRED";
            case "FAILED"        -> "TPL_FAILED";
            default              -> "TPL_DEFAULT";
        };
    }

    private Map<String, Map<String, String>> buildTemplateData(String eventType, Long orderId) {
        // 模板字段 (thing1/thing2/time/phrase) — 各模板字段不同, mock 给最简结构
        Map<String, Map<String, String>> data = new HashMap<>();
        data.put("thing1", Map.of("value", "订单 #" + orderId));
        data.put("thing2", Map.of("value", eventType));
        data.put("time3", Map.of("value", String.valueOf(System.currentTimeMillis() / 1000)));
        return data;
    }

    public static final String EVT_ADDED_TO_CART = "ADDED_TO_CART";
    public static final String EVT_PAID          = "PAID";
    public static final String EVT_EXPIRED       = "EXPIRED";
    public static final String EVT_FAILED        = "FAILED";
}
