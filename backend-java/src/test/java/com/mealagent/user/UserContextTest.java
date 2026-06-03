package com.mealagent.user;

import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;

import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicReference;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * UserContext ThreadLocal 行为测试（按 ADR 0005 §1）
 * <p>
 * 核心: 多租户隔离的基础是 ThreadLocal 正确写入/读取/清理。
 */
class UserContextTest {

    @AfterEach
    void tearDown() {
        // 测试残留不能影响下一个测试
        UserContext.clear();
    }

    @Test
    @DisplayName("set 后 current/currentUserId 可读, clear 后为 null")
    void setAndClear() {
        assertNull(UserContext.current(), "初始应为空");

        UserContext.PrincipalUser u = new UserContext.PrincipalUser(
                100L, "USER", "MP", "jti-a");
        UserContext.set(u);

        UserContext.PrincipalUser got = UserContext.current();
        assertNotNull(got);
        assertEquals(100L, got.getUserId());
        assertEquals("USER", got.getRole());
        assertEquals("MP", got.getClientType());
        assertEquals("jti-a", got.getJti());

        assertEquals(100L, UserContext.currentUserId());

        UserContext.clear();
        assertNull(UserContext.current(), "clear 后必须为 null");
        assertNull(UserContext.currentUserId());
    }

    @Test
    @DisplayName("currentUserId 在 current()=null 时返回 null 而非 NPE")
    void currentUserIdHandlesNull() {
        assertNull(UserContext.current());
        assertNull(UserContext.currentUserId(), "currentUserId 必须容忍 null");
    }

    @Test
    @DisplayName("ThreadLocal 在不同线程之间严格隔离（红线 3 - 多租户隔离）")
    void threadIsolation() throws Exception {
        UserContext.set(new UserContext.PrincipalUser(1L, "USER", "MP", "jti-1"));

        AtomicReference<Long> otherThreadUserId = new AtomicReference<>();
        CountDownLatch latch = new CountDownLatch(1);
        ExecutorService pool = Executors.newSingleThreadExecutor();
        try {
            pool.submit(() -> {
                try {
                    otherThreadUserId.set(UserContext.currentUserId());
                } finally {
                    UserContext.clear();
                }
                latch.countDown();
            });
            assertTrue(latch.await(2, TimeUnit.SECONDS));
        } finally {
            pool.shutdownNow();
        }

        assertNull(otherThreadUserId.get(), "子线程不应看到主线程的 ThreadLocal 值");
        // 主线程的上下文不应被子线程的 clear 污染
        assertEquals(1L, UserContext.currentUserId());
    }

    @Test
    @DisplayName("无参构造的 PrincipalUser 不抛异常")
    void principalUserNoArgs() {
        UserContext.PrincipalUser u = new UserContext.PrincipalUser();
        assertNull(u.getUserId());
        assertNull(u.getRole());
        assertNull(u.getClientType());
        assertNull(u.getJti());
    }
}
