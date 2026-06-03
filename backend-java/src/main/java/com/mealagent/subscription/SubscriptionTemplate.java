package com.mealagent.subscription;

import lombok.Getter;

import java.util.HashMap;
import java.util.Map;

/**
 * 微信订阅消息模板 ID 枚举 (按 ADR 0006 §2)。
 * <p>
 * 4 个关键节点推送 (一次性订阅, 用户每次 wx.requestSubscribeMessage 拉授权):
 *   1. MEAL_ADDED_TO_CART  — 加购成功
 *   2. ORDER_EXPIRED       — 30 分钟未支付
 *   3. RISK_HANDOFF        — 风控触发 (验证码 / 登录失效)
 *   4. DAILY_FAILURE       — 每日 19:00 失败汇总
 * <p>
 * 模板 ID 在微信公众平台 → 订阅消息 → 公共模板库 → 选"餐饮"类目 申请。
 * 真实 ID 待申请后填入 (此处为占位符, 走 mock 推送即可)。
 */
@Getter
public enum SubscriptionTemplate {

    MEAL_ADDED_TO_CART("MEAL_ADDED_TO_CART", "TPL_MEAL_ADDED_TO_CART",
            "您的外卖已加购完成，请在小程序确认付款"),
    ORDER_EXPIRED("ORDER_EXPIRED", "TPL_ORDER_EXPIRED",
            "订单已过期，下次见"),
    RISK_HANDOFF("RISK_HANDOFF", "TPL_RISK_HANDOFF",
            "请在手机上完成验证"),
    DAILY_FAILURE("DAILY_FAILURE", "TPL_DAILY_FAILURE",
            "今日 N 单失败，原因汇总");

    /** 业务事件名 (与 SubscriptionService.pushOrderEvent 等价) */
    private final String event;
    /** 公众平台申请的真实 template_id (占位, 申请后填入) */
    private final String templateId;
    /** 默认文案 (前端跳转页 / 通知预览用) */
    private final String defaultMessage;

    SubscriptionTemplate(String event, String templateId, String defaultMessage) {
        this.event = event;
        this.templateId = templateId;
        this.defaultMessage = defaultMessage;
    }

    /** 按事件名查模板 (eventType 字符串) */
    public static SubscriptionTemplate fromEvent(String eventType) {
        if (eventType == null) {
            return null;
        }
        for (SubscriptionTemplate t : values()) {
            if (t.event.equalsIgnoreCase(eventType)) {
                return t;
            }
        }
        return null;
    }

    /** 全量模板 ID 集合 (供运营 / 监控查询) */
    public static Map<String, String> allTemplateIds() {
        Map<String, String> m = new HashMap<>();
        for (SubscriptionTemplate t : values()) {
            m.put(t.event, t.templateId);
        }
        return m;
    }
}
