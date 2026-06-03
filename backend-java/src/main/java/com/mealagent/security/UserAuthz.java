package com.mealagent.security;

import com.mealagent.user.UserContext;
import com.mealagent.user.User.Role;
import org.springframework.stereotype.Component;

/**
 * 多租户隔离授权（按 ADR 0005 §4）
 * <p>
 * 用法：
 * <pre>
 *   &#64;PreAuthorize("&#64;userAuthz.canAccess(#userId)")
 *   public ApiResponse&lt;Xxx&gt; getXxx(Long userId) { ... }
 * </pre>
 * <p>
 * 规则：
 *  - ADMIN：可访问任何 userId
 *  - 其余：必须等于当前 ThreadLocal 的 userId
 */
@Component("userAuthz")
public class UserAuthz {

    public boolean canAccess(Long targetUserId) {
        UserContext.PrincipalUser current = UserContext.current();
        if (current == null) return false;
        if (current.getRole() != null && Role.ADMIN.name().equals(current.getRole())) {
            return true;
        }
        return targetUserId != null && targetUserId.equals(current.getUserId());
    }

    public boolean isJob() {
        UserContext.PrincipalUser current = UserContext.current();
        return current != null && Role.JOB.name().equals(current.getRole());
    }

    public boolean isAdmin() {
        UserContext.PrincipalUser current = UserContext.current();
        return current != null && Role.ADMIN.name().equals(current.getRole());
    }
}
