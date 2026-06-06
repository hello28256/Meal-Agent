package com.mealagent.user;

import com.mealagent.auth.WechatApiClient;
import com.mealagent.user.User.Role;
import com.mealagent.user.User.Status;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.math.BigDecimal;
import java.util.List;
import java.util.Optional;

/**
 * 用户服务（按 ADR 0005 §1 + §4）
 * <p>
 *  - 微信登录：code2session → openid/unionid 复用策略（已有 unionid → 复用；否则建新用户）
 *  - 多租户隔离：所有读写强制带 userId（除非管理员）
 *  - 软删：status=BANNED（不物理删除，留审计）
 */
@Slf4j
@Service
@RequiredArgsConstructor
public class UserService {

    private final UserRepository userRepo;
    private final UserPreferenceRepository prefRepo;
    private final WechatApiClient wechatApi;

    /**
     * 微信登录：拿 code 换 openid/unionid，再 find-or-create 用户。
     * 同一 unionid 多次登录复用同一 user。
     */
    @Transactional
    public User wxLogin(String code, String nickname, String avatarUrl) {
        WechatApiClient.Code2SessionResponse wx = wechatApi.code2Session(code);
        String openid = wx.getOpenid();
        String unionid = wx.getUnionid();
        if (openid == null) {
            throw new IllegalStateException("wechat code2session 缺少 openid");
        }
        // 1. 优先按 unionid 查
        if (unionid != null && !unionid.isEmpty()) {
            Optional<User> byUnion = userRepo.findByUnionid(unionid);
            if (byUnion.isPresent()) {
                User u = byUnion.get();
                // 补 miniapp_openid（首次从该小程序登录时可能为空）
                if (u.getMiniappOpenid() == null) {
                    u.setMiniappOpenid(openid);
                    u = userRepo.save(u);
                }
                log.info("[DEBUG] wxLogin 命中 unionid: userId={}", u.getId());
                return u;
            }
        }
        // 2. 否则按 miniapp_openid 查
        Optional<User> byOpen = userRepo.findByMiniappOpenid(openid);
        if (byOpen.isPresent()) {
            // 补 unionid
            User u = byOpen.get();
            if (unionid != null && !unionid.isEmpty() && u.getUnionid() == null) {
                u.setUnionid(unionid);
                u = userRepo.save(u);
            }
            log.info("[DEBUG] wxLogin 命中 miniapp_openid: userId={}", u.getId());
            return u;
        }
        // 3. 都没有 → 新建
        User newUser = User.builder()
                .unionid(unionid)
                .miniappOpenid(openid)
                .nickname(nickname)
                .avatarUrl(avatarUrl)
                .role(Role.USER)
                .status(Status.ACTIVE)
                .build();
        User saved = userRepo.save(newUser);
        log.info("[DEBUG] wxLogin 新建用户: userId={}", saved.getId());
        return saved;
    }

    /**
     * 按 ID 取用户（带多租户隔离 - 调用方需确保有权限）。
     */
    @Transactional(readOnly = true)
    public Optional<User> findById(Long userId) {
        return userRepo.findById(userId);
    }

    /**
     * 取用户偏好（不存在返回空壳）。
     */
    @Transactional(readOnly = true)
    public UserPreference getOrInitPreference(Long userId) {
        return prefRepo.findById(userId).orElseGet(() -> UserPreference.builder()
                .userId(userId)
                .budgetMax(BigDecimal.valueOf(30))   // 默认 ¥30 上限
                .tasteTags(List.of())
                .avoidMerchants(List.of())
                .build());
    }

    /**
     * 更新偏好（全量覆盖；null 字段保留原值）。
     */
    @Transactional
    public UserPreference updatePreference(Long userId, UserPreference patch) {
        UserPreference current = getOrInitPreference(userId);
        if (patch.getBudgetMax() != null) current.setBudgetMax(patch.getBudgetMax());
        if (patch.getTasteTags() != null) current.setTasteTags(patch.getTasteTags());
        if (patch.getAvoidMerchants() != null) current.setAvoidMerchants(patch.getAvoidMerchants());
        if (patch.getDeliveryAddr() != null) current.setDeliveryAddr(patch.getDeliveryAddr());
        return prefRepo.save(current);
    }

    /**
     * 更新昵称 / 头像。
     */
    @Transactional
    public User updateProfile(Long userId, String nickname, String avatarUrl) {
        User u = userRepo.findById(userId)
                .orElseThrow(() -> new IllegalArgumentException("user not found: " + userId));
        if (nickname != null) u.setNickname(nickname);
        if (avatarUrl != null) u.setAvatarUrl(avatarUrl);
        return userRepo.save(u);
    }

    /**
     * 取所有 ACTIVE 用户的 ID 列表（供 agent 拉活跃租户 / RabbitMQ 注册 consumer 用）。
     * 不返回昵称/unionid/手机号等敏感字段 — 跟 agent 端契约一致。
     */
    @Transactional(readOnly = true)
    public List<Long> findActiveUserIds() {
        return userRepo.findByStatus(Status.ACTIVE).stream()
                .map(User::getId)
                .toList();
    }
}
