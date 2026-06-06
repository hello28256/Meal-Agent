package com.mealagent.billing;

import lombok.Data;
import org.springframework.boot.context.properties.ConfigurationProperties;
import org.springframework.stereotype.Component;

/**
 * 计费策略配置 (按 ADR 0006 §3 计费模型)。
 */
@Data
@Component
@ConfigurationProperties(prefix = "meal-agent.billing")
public class BillingProperties {

    /** 7 天无理由退款窗口 (小时) */
    private int refundWindowHours = 24 * 7;

    /** FREE 试用天数 */
    private int trialDays = 7;

    /** PRO/TEAM 周期天数 */
    private int periodDays = 30;

    /** 7 天内全额退款 */
    private int noReasonDays = 7;

    /** 7 天后按剩余天数比例退 (按 periodDays 等比例折算) */
    private int prorataAfterDays = 7;
}
