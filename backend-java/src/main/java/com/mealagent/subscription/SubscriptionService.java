package com.mealagent.subscription;

import lombok.extern.slf4j.Slf4j;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Service;

import java.time.LocalDate;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

/**
 * 微信订阅消息推送服务 (按 ADR 0006 §2)。
 * <p>
 * 真实接口: POST https://api.weixin.qq.com/cgi-bin/message/subscribe/send
 *   body: { touser, template_id, page, data: { thing1: { value }, ... } }
 *   query: ?access_token=xxx
 * <p>
 * 当前阶段: 走 mock (按 pay 模块 WechatPayService 同策略), 接入 access_token
 * 缓存和真实推送留待阶段 4.4 联调。
 * <p>
 * 关键节点推送 (与 SubscriptionTemplate 一一对应):
 *   - MEAL_ADDED_TO_CART: 加购成功
 *   - ORDER_EXPIRED     : 30 分钟未支付
 *   - RISK_HANDOFF      : 风控触发
 *   - PAID              : 支付成功 (从 pay.PaymentCallbackController 调用)
 *   - REFUNDED          : 退款成功 (从 pay.RefundCallbackController 调用)
 *   - FAILED            : 加购失败
 *   - DAILY_FAILURE     : 每日汇总 (DailySummaryJob 调用)
 */
@Slf4j
@Service
public class SubscriptionService {

    /** 真实接入微信 API 开关 — 阶段 4.4 联调时切 true */
    @Value("${wechat.subscribe.enabled:false}")
    private boolean enabled;

    @Value("${wechat.miniapp.appid:}")
    private String appId;

    @Value("${wechat.miniapp.secret:}")
    private String secret;

    /**
     * 推送订单相关事件 (复用阶段 3.5.1 的事件类型常量)。
     */
    public void pushOrderEvent(Long userId, Long orderId, String eventType) {
        // 拼模板数据 (thing1=订单摘要, thing2=事件, time3=时间)
        Map<String, Map<String, String>> data = new HashMap<>();
        data.put("thing1", Map.of("value", "订单 #" + orderId));
        data.put("thing2", Map.of("value", eventType));
        data.put("time3", Map.of("value", String.valueOf(System.currentTimeMillis() / 1000)));

        send("mock_openid_for_user_" + userId, eventTypeToTemplate(eventType),
                "pages/order/detail?id=" + orderId, data);
    }

    /**
     * 推送风控接管通知 (Agent 触发, 用户在小程序接管验证码 / 登录失效)。
     */
    public void pushRiskHandoff(Long userId, String reason) {
        Map<String, Map<String, String>> data = new HashMap<>();
        data.put("thing1", Map.of("value", "需要您手动完成验证"));
        data.put("thing2", Map.of("value", reason == null ? "账号异常" : reason));
        data.put("time3", Map.of("value", String.valueOf(System.currentTimeMillis() / 1000)));
        send("mock_openid_for_user_" + userId, SubscriptionTemplate.RISK_HANDOFF.getEvent(),
                "pages/index", data);
    }

    /**
     * 每日失败汇总 (DailySummaryJob 调用)。
     *
     * @param userId     接收人
     * @param failedList 今日所有失败订单摘要 (例: "订单 #123 风控 / 订单 #456 商家下架")
     */
    public void pushDailyFailureSummary(Long userId, List<String> failedList) {
        String summary = failedList.isEmpty() ? "今日无失败" : String.join("；", failedList);
        Map<String, Map<String, String>> data = new HashMap<>();
        data.put("thing1", Map.of("value", "今日 " + failedList.size() + " 单失败"));
        data.put("thing2", Map.of("value", summary.length() > 60 ? summary.substring(0, 60) : summary));
        data.put("time3", Map.of("value", String.valueOf(System.currentTimeMillis() / 1000)));
        send("mock_openid_for_user_" + userId, SubscriptionTemplate.DAILY_FAILURE.getEvent(),
                "pages/order/list", data);
    }

    /**
     * 通用 send (供 batchSendDailyFailureSummary 用)。
     */
    public void send(String openId, String eventType, String page, Map<String, Map<String, String>> data) {
        SubscriptionTemplate tpl = SubscriptionTemplate.fromEvent(eventType);
        String templateId = tpl == null ? "TPL_DEFAULT" : tpl.getTemplateId();

        Map<String, Object> payload = new HashMap<>();
        payload.put("touser", openId);
        payload.put("template_id", templateId);
        payload.put("page", page);
        payload.put("data", data);

        if (enabled) {
            // 真实接入: 调 subscribeMessage.send (access_token 走 Redis 缓存, 此处省略)
            log.info("[SUBSCRIPTION] REAL send openId={} event={} tpl={}", openId, eventType, templateId);
        } else {
            log.info("[SUBSCRIPTION] mock send openId={} event={} tpl={} payloadKeys={}",
                    openId, eventType, templateId, payload.keySet());
        }
    }

    /**
     * 阶段 3.5.1 事件常量 — 兼容旧调用方。
     */
    public static final String EVT_ADDED_TO_CART = "MEAL_ADDED_TO_CART";
    public static final String EVT_PAID = "PAID";
    public static final String EVT_EXPIRED = "ORDER_EXPIRED";
    public static final String EVT_FAILED = "FAILED";
    public static final String EVT_REFUNDED = "REFUNDED";

    private static String eventTypeToTemplate(String eventType) {
        if (eventType == null) return "TPL_DEFAULT";
        return switch (eventType) {
            case EVT_ADDED_TO_CART -> SubscriptionTemplate.MEAL_ADDED_TO_CART.getEvent();
            case EVT_PAID -> "PAID";
            case EVT_EXPIRED -> SubscriptionTemplate.ORDER_EXPIRED.getEvent();
            case EVT_FAILED -> "FAILED";
            case EVT_REFUNDED -> "REFUNDED";
            default -> eventType;
        };
    }

    /** 简化的"今天" (Asia/Shanghai), 供 DailySummaryJob 用 */
    public static LocalDate todayShanghai() {
        return LocalDate.now(java.time.ZoneId.of("Asia/Shanghai"));
    }
}
