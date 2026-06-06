package com.mealagent.billing;

import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.security.SecureRandom;
import java.time.LocalDateTime;
import java.util.ArrayList;
import java.util.List;

/**
 * 卡密服务 (按 ADR 0006 §3 卡密系统)。
 * <p>
 * 真实运营场景:
 *   - 运营后台"生成卡密": 批量创建一批 N 天的 PRO/TEAM 兑换码
 *   - 用户在小程序"兑换": 调 BillingService.activateRedeemCode
 * <p>
 * 卡密格式: MA-XXXX-XXXX-XXXX-XXXX (Base32, 易读易输入)
 */
@Slf4j
@Service
@RequiredArgsConstructor
public class RedeemCodeService {

    private static final SecureRandom RANDOM = new SecureRandom();
    private static final char[] BASE32_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789".toCharArray();

    private final RedeemCodeRepository repo;

    /**
     * 批量生成卡密。
     *
     * @param plan         套餐 (PRO / TEAM)
     * @param durationDays 有效天数
     * @param count        生成数量
     * @return 卡密字符串列表
     */
    @Transactional
    public List<String> generateCodes(BillingPlan plan, int durationDays, int count) {
        if (plan == BillingPlan.FREE) {
            throw new IllegalArgumentException("FREE 套餐不发卡");
        }
        if (count <= 0 || count > 1000) {
            throw new IllegalArgumentException("单次生成 1-1000 张");
        }
        List<String> codes = new ArrayList<>(count);
        LocalDateTime now = LocalDateTime.now();
        for (int i = 0; i < count; i++) {
            String code = nextCode();
            RedeemCode r = RedeemCode.builder()
                    .code(code)
                    .plan(plan)
                    .durationDays(durationDays)
                    .status(RedeemCode.Status.UNUSED)
                    .createdAt(now)
                    .build();
            repo.save(r);
            codes.add(code);
        }
        log.info("[REDEEM] generated count={} plan={} days={}", count, plan, durationDays);
        return codes;
    }

    /**
     * 校验 + 兑换 (包装 BillingService.activateRedeemCode 写一层"先查"接口)。
     */
    public RedeemCode peek(String code) {
        return repo.findByCode(code).orElse(null);
    }

    // ---------- helpers ----------

    private String nextCode() {
        StringBuilder sb = new StringBuilder("MA-");
        for (int seg = 0; seg < 4; seg++) {
            for (int i = 0; i < 4; i++) {
                sb.append(BASE32_ALPHABET[RANDOM.nextInt(BASE32_ALPHABET.length)]);
            }
            if (seg < 3) sb.append('-');
        }
        return sb.toString();
    }
}
