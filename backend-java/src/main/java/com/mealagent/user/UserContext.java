package com.mealagent.user;

import com.mealagent.auth.JwtUtil;
import lombok.AllArgsConstructor;
import lombok.Data;
import lombok.NoArgsConstructor;

/**
 * 当前登录用户上下文（ThreadLocal，按 ADR 0005 §1）
 * <p>
 * 由 JwtAuthFilter 在解析 JWT 后写入，业务层通过 {@link #currentUserId()} 取 userId。
 * Spring Security 同时把当前用户塞进 SecurityContextHolder（通过 PrincipalUser），
 * 两者冗余以便非 @PreAuthorize 场景也能拿到。
 * <p>
 * 必须配合 {@link com.mealagent.security.UserAuthz} 的 canAccess 做多租户隔离。
 */
public final class UserContext {

    private static final ThreadLocal<PrincipalUser> HOLDER = new ThreadLocal<>();

    private UserContext() {}

    public static void set(PrincipalUser user) {
        HOLDER.set(user);
    }

    public static PrincipalUser current() {
        return HOLDER.get();
    }

    public static Long currentUserId() {
        PrincipalUser u = HOLDER.get();
        return u == null ? null : u.getUserId();
    }

    public static void clear() {
        HOLDER.remove();
    }

    @Data
    @NoArgsConstructor
    @AllArgsConstructor
    public static class PrincipalUser {
        private Long userId;
        private String role;
        /** MP / WEB / JOB */
        private String clientType;
        private String jti;

        public boolean hasRole(JwtUtil ignored) { return role != null; }
    }
}
