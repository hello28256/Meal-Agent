package com.mealagent.security;

import com.mealagent.auth.JwtUtil;
import com.mealagent.user.UserContext;
import io.jsonwebtoken.Claims;
import io.jsonwebtoken.JwtException;
import io.jsonwebtoken.Jwts;
import jakarta.servlet.FilterChain;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.InjectMocks;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.mock.web.MockHttpServletResponse;
import org.springframework.security.core.Authentication;
import org.springframework.security.core.context.SecurityContextHolder;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.doAnswer;
import static org.mockito.Mockito.doThrow;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.times;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

/**
 * JwtAuthFilter 单元测试 - 用 Mockito mock 掉下游依赖 (JwtUtil / Blacklist / FilterChain).
 * <p>
 * 重点覆盖:
 *  - 合法 Bearer token -> 解析 + 注入 UserContext + SecurityContext
 *  - 过期/签名错 -> 不写 SecurityContext, 但仍继续 chain
 *  - refresh token 用于业务 API -> 拒绝
 *  - 撤销黑名单 -> 拒绝
 *  - 无 Authorization / 非 Bearer -> 跳过
 *  - finally 必须清理 ThreadLocal
 */
@ExtendWith(MockitoExtension.class)
class JwtAuthFilterTest {

    @Mock
    private JwtUtil jwtUtil;
    @Mock
    private RefreshTokenBlacklist blacklist;
    @Mock
    private FilterChain filterChain;

    @InjectMocks
    private JwtAuthFilter filter;

    @BeforeEach
    void setUp() {
        SecurityContextHolder.clearContext();
        UserContext.clear();
    }

    @AfterEach
    void tearDown() {
        SecurityContextHolder.clearContext();
        UserContext.clear();
    }

    @Test
    @DisplayName("合法 Bearer access token -> 注入 UserContext + SecurityContext")
    void validBearerTokenSetsContext() throws Exception {
        MockHttpServletRequest req = new MockHttpServletRequest();
        MockHttpServletResponse resp = new MockHttpServletResponse();
        req.addHeader("Authorization", "Bearer valid-token");

        Claims claims = claimsStub(42L, "USER", "MP", JwtUtil.TOKEN_TYPE_ACCESS, "jti-1");
        when(jwtUtil.parse("valid-token")).thenReturn(claims);
        when(blacklist.isRevoked("jti-1")).thenReturn(false);

        // 抓取 chain.doFilter 执行瞬间的 UserContext (此时 filter 还没 finally-clear)
        final UserContext.PrincipalUser[] captured = new UserContext.PrincipalUser[1];
        final Authentication[] capturedAuth = new Authentication[1];
        doAnswer(inv -> {
            captured[0] = UserContext.current();
            capturedAuth[0] = SecurityContextHolder.getContext().getAuthentication();
            return null;
        }).when(filterChain).doFilter(any(HttpServletRequest.class), any(HttpServletResponse.class));

        filter.doFilter(req, resp, filterChain);

        // 验证注入时的状态
        assertNotNull(captured[0], "UserContext 必须被注入 (在 chain.doFilter 期间)");
        assertEquals(42L, captured[0].getUserId());
        assertEquals("USER", captured[0].getRole());
        assertEquals("MP", captured[0].getClientType());
        assertEquals("jti-1", captured[0].getJti());

        assertNotNull(capturedAuth[0]);
        assertEquals("ROLE_USER", capturedAuth[0].getAuthorities().iterator().next().getAuthority());

        verify(filterChain, times(1)).doFilter(req, resp);

        // finally 必须清理 ThreadLocal (红线 4)
        assertNull(UserContext.current());
        assertNull(SecurityContextHolder.getContext().getAuthentication());
    }

    @Test
    @DisplayName("无 Authorization 头 -> 跳过解析, 但仍继续 chain")
    void noAuthHeaderSkips() throws Exception {
        MockHttpServletRequest req = new MockHttpServletRequest();
        MockHttpServletResponse resp = new MockHttpServletResponse();

        filter.doFilter(req, resp, filterChain);

        assertNull(UserContext.current());
        assertNull(SecurityContextHolder.getContext().getAuthentication());
        verify(jwtUtil, never()).parse(any());
        verify(filterChain).doFilter(req, resp);
    }

    @Test
    @DisplayName("非 Bearer 前缀 (例如 Basic) -> 跳过解析")
    void nonBearerPrefixSkips() throws Exception {
        MockHttpServletRequest req = new MockHttpServletRequest();
        req.addHeader("Authorization", "Basic dXNlcjpwYXNz");
        MockHttpServletResponse resp = new MockHttpServletResponse();

        filter.doFilter(req, resp, filterChain);

        verify(jwtUtil, never()).parse(any());
        verify(filterChain).doFilter(req, resp);
    }

    @Test
    @DisplayName("JWT 解析抛异常 (过期/签名错) -> 不写 SecurityContext, 继续 chain")
    void expiredOrBadSignatureContinuesChain() throws Exception {
        MockHttpServletRequest req = new MockHttpServletRequest();
        req.addHeader("Authorization", "Bearer broken-token");
        MockHttpServletResponse resp = new MockHttpServletResponse();

        when(jwtUtil.parse("broken-token")).thenThrow(new JwtException("expired"));

        filter.doFilter(req, resp, filterChain);

        assertNull(UserContext.current());
        assertNull(SecurityContextHolder.getContext().getAuthentication());
        verify(filterChain).doFilter(req, resp);
    }

    @Test
    @DisplayName("refresh token 用于业务 API -> 拒绝写入 context, 继续 chain")
    void refreshTokenRejected() throws Exception {
        MockHttpServletRequest req = new MockHttpServletRequest();
        req.addHeader("Authorization", "Bearer refresh-token");
        MockHttpServletResponse resp = new MockHttpServletResponse();

        Claims claims = claimsStub(99L, "USER", "MP", JwtUtil.TOKEN_TYPE_REFRESH, "ref-jti");
        when(jwtUtil.parse("refresh-token")).thenReturn(claims);

        filter.doFilter(req, resp, filterChain);

        assertNull(UserContext.current(), "refresh token 不得注入 UserContext");
        assertNull(SecurityContextHolder.getContext().getAuthentication());
        // 黑名单应不被查询 (因为 typ=refresh 时短路返回)
        verify(blacklist, never()).isRevoked(any());
        verify(filterChain).doFilter(req, resp);
    }

    @Test
    @DisplayName("黑名单中的 jti -> 拒绝注入, 继续 chain")
    void blacklistedJtiRejected() throws Exception {
        MockHttpServletRequest req = new MockHttpServletRequest();
        req.addHeader("Authorization", "Bearer revoked-token");
        MockHttpServletResponse resp = new MockHttpServletResponse();

        Claims claims = claimsStub(1L, "USER", "MP", JwtUtil.TOKEN_TYPE_ACCESS, "revoked-jti");
        when(jwtUtil.parse("revoked-token")).thenReturn(claims);
        when(blacklist.isRevoked("revoked-jti")).thenReturn(true);

        filter.doFilter(req, resp, filterChain);

        assertNull(UserContext.current());
        assertNull(SecurityContextHolder.getContext().getAuthentication());
        verify(filterChain).doFilter(req, resp);
    }

    @Test
    @DisplayName("chain 抛异常时 finally 也要清理 ThreadLocal")
    void finallyAlwaysClears() throws Exception {
        MockHttpServletRequest req = new MockHttpServletRequest();
        MockHttpServletResponse resp = new MockHttpServletResponse();

        doThrow(new jakarta.servlet.ServletException("downstream boom"))
                .when(filterChain).doFilter(any(HttpServletRequest.class), any(HttpServletResponse.class));

        try {
            filter.doFilter(req, resp, filterChain);
        } catch (Exception ignored) {
            // expected
        }

        assertNull(UserContext.current(), "finally 块必须清空 UserContext");
        assertNull(SecurityContextHolder.getContext().getAuthentication());
    }

    // ---- helpers ----

    private Claims claimsStub(long userId, String role, String clientType,
                              String typ, String jti) {
        // JJWT 0.12 推荐: Jwts.claims() builder
        return Jwts.claims()
                .subject(String.valueOf(userId))
                .id(jti)
                .add(JwtUtil.CLAIM_USER_ID, userId)
                .add(JwtUtil.CLAIM_ROLE, role)
                .add(JwtUtil.CLAIM_CLIENT_TYPE, clientType)
                .add(JwtUtil.CLAIM_TOKEN_TYPE, typ)
                .build();
    }
}
