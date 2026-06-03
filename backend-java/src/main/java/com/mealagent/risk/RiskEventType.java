package com.mealagent.risk;

import lombok.AllArgsConstructor;
import lombok.Data;
import lombok.NoArgsConstructor;

/**
 * 异常事件上报请求体（按 ADR 0006 §4）。
 * <p>
 * 由 Agent Python 端（vlm_fallback / 验证码 / 登录态失效 / Toast 错误 / UI 改版时）调
 * POST /api/v1/risk/event 上报。
 */
@Data
@NoArgsConstructor
@AllArgsConstructor
public class RiskEventType {

    public enum Type {
        /** 验证码出现（高严重） */
        CAPTCHA,
        /** 登录态失效（高严重） */
        LOGIN_EXPIRED,
        /** 登录失败（中严重） */
        LOGIN_FAIL,
        /** UI 改版（低严重，VLM 兜底后会自愈） */
        UI_CHANGED,
        /** Toast 错误（低严重） */
        TOAST_ERROR,
        /** 加购成功（用来加分母） */
        CART_SUCCESS
    }

    private Long userId;
    private Type type;
    /** Agent 端的 taskId，可选 */
    private String taskId;
    /** 备注 / 错误描述，可选 */
    private String remark;
}
