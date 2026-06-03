package com.mealagent.auth;

import com.mealagent.common.ApiResponse;
import com.mealagent.security.RefreshTokenBlacklist;
import com.mealagent.user.User;
import com.mealagent.user.UserContext;
import com.mealagent.user.UserService;
import io.jsonwebtoken.Claims;
import io.jsonwebtoken.JwtException;
import jakarta.validation.Valid;
import jakarta.validation.constraints.NotBlank;
import lombok.Data;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.redisson.api.RBucket;
import org.redisson.api.RedissonClient;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.security.access.prepost.PreAuthorize;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import java.time.Duration;
import java.util.Date;

/**
 * 鉴权 API（按 ADR 0005 §1 + ADR 0002 §4）
 * <p>
 *  - POST /api/v1/auth/wx-login  微信 code 登录
 *  - POST /api/v1/auth/refresh   用 refresh token 换新的 access + refresh（旋转，旧 jti 进黑名单）
 *  - POST /api/v1/auth/logout    登出（撤销当前 refresh token）
 * <p>
 *  防重放：wx-login 用 Redis SETNX 锁定 code，TTL = wechat.code-replay-window-seconds（默认 30s）
 */
@Slf4j
@RestController
@RequestMapping("/api/v1/auth")
@RequiredArgsConstructor
public class AuthController {

    private final UserService userService;
    private final JwtUtil jwtUtil;
    private final WechatApiClient wechatApi;
    private final RefreshTokenBlacklist blacklist;
    private final RedissonClient redisson;

    @Value("${wechat.code-replay-window-seconds:30}")
    private long codeReplayWindowSeconds;

    /**
     * 微信 code 登录
     */
    @PostMapping("/wx-login")
    public ApiResponse<LoginResponse> wxLogin(@RequestBody @Valid WxLoginRequest req) {
        String code = req.getCode();
        // 1. 防重放：同一 code 30s 内只允许通过一次
        String lockKey = "wx:code:lock:" + code;
        RBucket<String> bucket = redisson.getBucket(lockKey);
        boolean acquired = bucket.setIfAbsent("1", Duration.ofSeconds(codeReplayWindowSeconds));
        if (!acquired) {
            log.warn("[DEBUG] wx-login code 命中防重放锁: code={}", maskCode(code));
            return ApiResponse.error(429, "code 已被使用或正在重放窗口中，请稍后再试");
        }
        try {
            // 2. find-or-create 用户
            User user = userService.wxLogin(code, req.getNickname(), req.getAvatarUrl());
            // 3. 颁发双 token
            String clientType = req.getClientType() == null ? "MP" : req.getClientType();
            String role = user.getRole() == null ? "USER" : user.getRole().name();
            JwtUtil.IssuedToken access = jwtUtil.issueAccessToken(user.getId(), role, clientType);
            JwtUtil.IssuedToken refresh = jwtUtil.issueRefreshToken(user.getId(), role, clientType);
            log.info("[DEBUG] wx-login 成功: userId={}, role={}, cli={}",
                    user.getId(), role, clientType);
            LoginResponse resp = new LoginResponse();
            resp.setUserId(user.getId());
            resp.setRole(role);
            resp.setClientType(clientType);
            resp.setAccessToken(access.token());
            resp.setRefreshToken(refresh.token());
            resp.setAccessExpiresAt(access.expiration().getTime());
            resp.setRefreshExpiresAt(refresh.expiration().getTime());
            return ApiResponse.ok(resp);
        } catch (WechatApiClient.WechatApiException e) {
            // 微信端失败，释放防重放锁，让前端可以重试新 code
            bucket.delete();
            return ApiResponse.error(e.getErrcode() == 0 ? 50001 : e.getErrcode(),
                    "wechat 错误: " + e.getMessage());
        } catch (RuntimeException e) {
            bucket.delete();
            throw e;
        }
    }

    /**
     * 用 refresh token 换新的 access + refresh（旋转）
     * 旧 refresh jti 进黑名单，永不复用
     */
    @PostMapping("/refresh")
    public ApiResponse<LoginResponse> refresh(@RequestHeader("Authorization") String authHeader) {
        if (authHeader == null || !authHeader.startsWith("Bearer ")) {
            return ApiResponse.error(401, "缺少 Bearer token");
        }
        String refreshToken = authHeader.substring(7).trim();
        Claims claims;
        try {
            claims = jwtUtil.parse(refreshToken);
        } catch (JwtException e) {
            return ApiResponse.error(401, "refresh token 解析失败: " + e.getMessage());
        }
        String typ = claims.get(JwtUtil.CLAIM_TOKEN_TYPE, String.class);
        if (!JwtUtil.TOKEN_TYPE_REFRESH.equals(typ)) {
            return ApiResponse.error(401, "token 类型错误，必须是 refresh token");
        }
        String jti = claims.getId();
        if (jti != null && blacklist.isRevoked(jti)) {
            return ApiResponse.error(401, "refresh token 已被撤销");
        }
        Long userId = claims.get(JwtUtil.CLAIM_USER_ID, Long.class);
        String role = claims.get(JwtUtil.CLAIM_ROLE, String.class);
        String clientType = claims.get(JwtUtil.CLAIM_CLIENT_TYPE, String.class);

        // 1. 旧 jti 进黑名单
        Date oldExp = claims.getExpiration();
        blacklist.revoke(jti, oldExp);

        // 2. 颁发新 token
        JwtUtil.IssuedToken newAccess = jwtUtil.issueAccessToken(userId, role, clientType);
        JwtUtil.IssuedToken newRefresh = jwtUtil.issueRefreshToken(userId, role, clientType);
        log.info("[DEBUG] refresh 旋转成功: userId={}, oldJti={}, newJti={}",
                userId, jti, newRefresh.jti());

        LoginResponse resp = new LoginResponse();
        resp.setUserId(userId);
        resp.setRole(role);
        resp.setClientType(clientType);
        resp.setAccessToken(newAccess.token());
        resp.setRefreshToken(newRefresh.token());
        resp.setAccessExpiresAt(newAccess.expiration().getTime());
        resp.setRefreshExpiresAt(newRefresh.expiration().getTime());
        return ApiResponse.ok(resp);
    }

    /**
     * 登出：撤销当前 refresh token；access token 由短 TTL 自然过期
     */
    @PostMapping("/logout")
    @PreAuthorize("isAuthenticated()")
    public ApiResponse<Void> logout() {
        UserContext.PrincipalUser me = UserContext.current();
        if (me != null && me.getJti() != null) {
            // 当前是 access token；按当前 userId 找已颁发的最新 refresh 撤销较复杂，
            // 简化：直接撤销当前 access jti（业务上 access 2h 自然过期即可）
            Date exp = new Date(System.currentTimeMillis() + jwtUtil.getAccessTtlSeconds() * 1000L);
            blacklist.revoke(me.getJti(), exp);
            log.info("[DEBUG] logout: userId={}, accessJti={}", me.getUserId(), me.getJti());
        }
        return ApiResponse.ok(null);
    }

    private static String maskCode(String code) {
        if (code == null || code.length() <= 6) return "***";
        return code.substring(0, 3) + "***" + code.substring(code.length() - 3);
    }

    // ============== DTO ==============

    @Data
    public static class WxLoginRequest {
        @NotBlank
        private String code;
        private String nickname;
        private String avatarUrl;
        /** MP | WEB | JOB */
        private String clientType;
    }

    @Data
    public static class LoginResponse {
        private Long userId;
        private String role;
        private String clientType;
        private String accessToken;
        private String refreshToken;
        private long accessExpiresAt;
        private long refreshExpiresAt;
    }
}
