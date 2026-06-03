package com.mealagent.risk;

import lombok.Data;
import org.springframework.boot.context.properties.ConfigurationProperties;
import org.springframework.stereotype.Component;

/**
 * 风控阈值配置（按 ADR 0006 §4）。
 * 在 application.yml 的 meal-agent.risk.* 段配置。
 */
@Data
@Component
@ConfigurationProperties(prefix = "meal-agent.risk")
public class RiskProperties {

    /** 7 天异常次数 > 该值 → RISKY */
    private int riskyThreshold = 3;

    /** 7 天异常次数 > 该值 → CRITICAL */
    private int criticalThreshold = 5;

    /** RISKY 冷却时长（小时） */
    private int riskyCooldownHours = 24;

    /** CRITICAL 冷却时长（天） */
    private int criticalCooldownDays = 7;

    /** 同账号 1 小时内最多使用的不同 IP 数 */
    private int maxDistinctIpsPerHour = 3;

    /** IP 池刷新间隔（秒） */
    private int ipPoolRefreshSeconds = 60;
}
