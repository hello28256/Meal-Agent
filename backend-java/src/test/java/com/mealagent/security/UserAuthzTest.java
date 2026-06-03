package com.mealagent.security;

import com.mealagent.user.UserContext;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * UserAuthz.canAccess / isAdmin / isJob 单元测试 (按 ADR 0005 §4)
 * <p>
 * 核心红线: 多租户严格隔离 - 普通用户只能访问自己, ADMIN 全开。
 */
class UserAuthzTest {

    private final UserAuthz authz = new UserAuthz();

    @AfterEach
    void tearDown() {
        UserContext.clear();
    }

    @Test
    @DisplayName("无上下文 -> canAccess 任何 userId 均为 false")
    void noContextRejectsAll() {
        UserContext.clear();
        assertFalse(authz.canAccess(1L));
        assertFalse(authz.canAccess(null));
        assertFalse(authz.isAdmin());
        assertFalse(authz.isJob());
    }

    @Test
    @DisplayName("普通 USER: 只能访问自己, 别人一律拒绝")
    void plainUserCanOnlyAccessSelf() {
        UserContext.set(new UserContext.PrincipalUser(10L, "USER", "MP", "jti-1"));

        assertTrue(authz.canAccess(10L), "USER 应能访问自己");
        assertFalse(authz.canAccess(11L), "USER 不得访问别人");
        assertFalse(authz.canAccess(0L));
        assertFalse(authz.canAccess(null), "USER 不得在 null 时通过");

        assertFalse(authz.isAdmin());
        assertFalse(authz.isJob());
    }

    @Test
    @DisplayName("ADMIN: 可访问任何 userId (实现对 null 也短路放行)")
    void adminCanAccessAnyone() {
        UserContext.set(new UserContext.PrincipalUser(10L, "ADMIN", "WEB", "jti-2"));

        assertTrue(authz.canAccess(10L));
        assertTrue(authz.canAccess(11L));
        assertTrue(authz.canAccess(0L));
        assertTrue(authz.canAccess(Long.MAX_VALUE));
        // 当前实现: ADMIN 分支无条件返回 true, 即使 target=null 也放行
        assertTrue(authz.canAccess(null), "ADMIN 短路 true, 现行实现对 null 也返回 true");

        assertTrue(authz.isAdmin());
        assertFalse(authz.isJob());
    }

    @Test
    @DisplayName("JOB: 角色 == JOB, canAccess 仅能访问自己, isJob=true")
    void jobRole() {
        UserContext.set(new UserContext.PrincipalUser(99L, "JOB", "JOB", "jti-job"));

        assertTrue(authz.canAccess(99L), "JOB 访问自己 OK");
        assertFalse(authz.canAccess(100L), "JOB 不应访问别人 (即使是别的 JOB)");
        assertFalse(authz.isAdmin());
        assertTrue(authz.isJob());
    }

    @Test
    @DisplayName("role=null 的兜底: 当作 USER 处理, 仅能访问自己")
    void nullRoleDefaultsToUser() {
        UserContext.set(new UserContext.PrincipalUser(5L, null, "MP", "jti-x"));

        assertTrue(authz.canAccess(5L));
        assertFalse(authz.canAccess(6L));
        assertFalse(authz.isAdmin());
        assertFalse(authz.isJob());
    }

    @Test
    @DisplayName("多用户串行隔离: 切换 ThreadLocal 后, 决策立刻跟随")
    void threadLocalSwitching() {
        UserContext.set(new UserContext.PrincipalUser(1L, "USER", "MP", "a"));
        assertTrue(authz.canAccess(1L));
        assertFalse(authz.canAccess(2L));

        UserContext.set(new UserContext.PrincipalUser(2L, "USER", "MP", "b"));
        assertFalse(authz.canAccess(1L));
        assertTrue(authz.canAccess(2L));

        // ADMIN 切换
        UserContext.set(new UserContext.PrincipalUser(3L, "ADMIN", "WEB", "c"));
        assertTrue(authz.canAccess(1L));
        assertTrue(authz.canAccess(2L));
        assertTrue(authz.isAdmin());
    }
}
