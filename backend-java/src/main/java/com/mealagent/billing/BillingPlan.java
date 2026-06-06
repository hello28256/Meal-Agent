package com.mealagent.billing;

/**
 * 套餐枚举 (按 ADR 0006 §3 计费模型)。
 * <p>
 * FREE  : 免费试用 7 天, 每天 1 单上限
 * PRO   : ¥19/月, 每天 5 单, 智能拟人化增强
 * TEAM  : ¥99/月, 无限单, 团队管理 + 优先风控资源
 */
public enum BillingPlan {
    FREE(0, 1, 0),
    PRO(19_00, 5, 30),
    TEAM(99_00, Integer.MAX_VALUE, 30);

    /** 月费 (分) */
    private final int priceFen;
    /** 每日单数上限 (Integer.MAX_VALUE 表示无限) */
    private final int dailyOrderLimit;
    /** 周期天数 */
    private final int periodDays;

    BillingPlan(int priceFen, int dailyOrderLimit, int periodDays) {
        this.priceFen = priceFen;
        this.dailyOrderLimit = dailyOrderLimit;
        this.periodDays = periodDays;
    }

    public int getPriceFen() {
        return priceFen;
    }

    public int getDailyOrderLimit() {
        return dailyOrderLimit;
    }

    public int getPeriodDays() {
        return periodDays;
    }

    public boolean isPaid() {
        return this != FREE;
    }

    /** 字符串 -> 枚举 (容错: null/小写/未知都抛 IllegalArgumentException) */
    public static BillingPlan fromString(String name) {
        if (name == null) {
            throw new IllegalArgumentException("套餐名不能为空");
        }
        for (BillingPlan p : values()) {
            if (p.name().equalsIgnoreCase(name)) return p;
        }
        throw new IllegalArgumentException("未知套餐: " + name);
    }
}
