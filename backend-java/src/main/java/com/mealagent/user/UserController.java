package com.mealagent.user;

import com.mealagent.common.ApiResponse;
import jakarta.validation.Valid;
import jakarta.validation.constraints.DecimalMax;
import jakarta.validation.constraints.DecimalMin;
import jakarta.validation.constraints.Size;
import lombok.Data;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.security.access.prepost.PreAuthorize;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PutMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import java.math.BigDecimal;
import java.util.List;

/**
 * 用户 API（按 ADR 0005 §1）
 * <p>
 *  - GET  /api/v1/users/me         当前用户信息
 *  - PUT  /api/v1/users/me         更新昵称/头像
 *  - GET  /api/v1/users/me/preferences
 *  - PUT  /api/v1/users/me/preferences
 *  <p>
 *  所有端点都强制 @PreAuthorize 已登录，并通过 UserContext.currentUserId() 注入 userId。
 */
@Slf4j
@RestController
@RequestMapping("/api/v1/users")
@RequiredArgsConstructor
public class UserController {

    private final UserService userService;

    @GetMapping("/me")
    @PreAuthorize("isAuthenticated()")
    public ApiResponse<UserDto> me() {
        Long uid = UserContext.currentUserId();
        User u = userService.findById(uid)
                .orElseThrow(() -> new IllegalStateException("user missing: " + uid));
        return ApiResponse.ok(UserDto.from(u));
    }

    @PutMapping("/me")
    @PreAuthorize("isAuthenticated()")
    public ApiResponse<UserDto> updateMe(@RequestBody @Valid UpdateProfileRequest req) {
        Long uid = UserContext.currentUserId();
        User u = userService.updateProfile(uid, req.getNickname(), req.getAvatarUrl());
        return ApiResponse.ok(UserDto.from(u));
    }

    @GetMapping("/me/preferences")
    @PreAuthorize("isAuthenticated()")
    public ApiResponse<UserPreferenceDto> getPreference() {
        Long uid = UserContext.currentUserId();
        return ApiResponse.ok(UserPreferenceDto.from(userService.getOrInitPreference(uid)));
    }

    @PutMapping("/me/preferences")
    @PreAuthorize("isAuthenticated()")
    public ApiResponse<UserPreferenceDto> updatePreference(@RequestBody @Valid UpdatePreferenceRequest req) {
        Long uid = UserContext.currentUserId();
        UserPreference patch = UserPreference.builder()
                .budgetMax(req.getBudgetMax())
                .tasteTags(req.getTasteTags())
                .avoidMerchants(req.getAvoidMerchants())
                .deliveryAddr(req.getDeliveryAddr())
                .build();
        return ApiResponse.ok(UserPreferenceDto.from(userService.updatePreference(uid, patch)));
    }

    /**
     * 取所有 ACTIVE 用户 ID 列表（供 agent-python 启动时注册 RabbitMQ consumer）。
     * 契约: GET /api/v1/users/active -> {"code":0,"data":{"users":[1,2,...]}}
     * 注意: SecurityConfig 已放行此 path, 不需要 token。
     * TODO(生产): 改用 service token 校验或 IP 白名单,避免泄露用户 ID 列表。
     */
    @GetMapping("/active")
    public ApiResponse<ActiveUsersResponse> listActive() {
        return ApiResponse.ok(new ActiveUsersResponse(userService.findActiveUserIds()));
    }

    // ============== DTO ==============

    /** /active 端点响应包装:agent 端期望顶层是 {"users": [...]}。 */
    public record ActiveUsersResponse(List<Long> users) {
    }

    @Data
    public static class UserDto {
        private Long id;
        private String nickname;
        private String avatarUrl;
        private String role;
        private String status;

        public static UserDto from(User u) {
            UserDto d = new UserDto();
            d.id = u.getId();
            d.nickname = u.getNickname();
            d.avatarUrl = u.getAvatarUrl();
            d.role = u.getRole() == null ? null : u.getRole().name();
            d.status = u.getStatus() == null ? null : u.getStatus().name();
            return d;
        }
    }

    @Data
    public static class UpdateProfileRequest {
        @Size(max = 64)
        private String nickname;
        @Size(max = 256)
        private String avatarUrl;
    }

    @Data
    public static class UserPreferenceDto {
        private BigDecimal budgetMax;
        private List<String> tasteTags;
        private List<String> avoidMerchants;
        private String deliveryAddr;

        public static UserPreferenceDto from(UserPreference p) {
            UserPreferenceDto d = new UserPreferenceDto();
            d.budgetMax = p.getBudgetMax();
            d.tasteTags = p.getTasteTags();
            d.avoidMerchants = p.getAvoidMerchants();
            d.deliveryAddr = p.getDeliveryAddr();
            return d;
        }
    }

    @Data
    public static class UpdatePreferenceRequest {
        @DecimalMin("0.01")
        @DecimalMax("9999.99")
        private BigDecimal budgetMax;
        private List<String> tasteTags;
        private List<String> avoidMerchants;
        @Size(max = 256)
        private String deliveryAddr;
    }
}
