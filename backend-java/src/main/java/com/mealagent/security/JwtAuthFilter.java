package com.mealagent.security;

import com.mealagent.auth.JwtUtil;
import com.mealagent.user.UserContext;
import io.jsonwebtoken.Claims;
import io.jsonwebtoken.JwtException;
import jakarta.servlet.FilterChain;
import jakarta.servlet.ServletException;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.security.authentication.UsernamePasswordAuthenticationToken;
import org.springframework.security.core.authority.SimpleGrantedAuthority;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.stereotype.Component;
import org.springframework.web.filter.OncePerRequestFilter;

import java.io.IOException;
import java.util.List;

/**
 * JWT 鉴权过滤器（按 ADR 0005 §1）
 * <p>
 *  - 解析 Authorization: Bearer xxx
 *  - 校验签名 / 过期
 *  - 把 userId / role / clientType / jti 塞进 SecurityContext + UserContext（ThreadLocal）
 *  - 解析失败：不抛 401（交给 SecurityFilterChain 的 entryPoint 统一返回）
 */
@Slf4j
@Component
@RequiredArgsConstructor
public class JwtAuthFilter extends OncePerRequestFilter {

    private static final String HEADER = "Authorization";
    private static final String PREFIX = "Bearer ";

    private final JwtUtil jwtUtil;
    private final RefreshTokenBlacklist blacklist;

    @Override
    protected void doFilterInternal(HttpServletRequest request,
                                    HttpServletResponse response,
                                    FilterChain chain) throws ServletException, IOException {
        String header = request.getHeader(HEADER);
        if (header != null && header.startsWith(PREFIX)) {
            String token = header.substring(PREFIX.length()).trim();
            try {
                Claims claims = jwtUtil.parse(token);
                String typ = claims.get(JwtUtil.CLAIM_TOKEN_TYPE, String.class);
                String jti = claims.getId();

                // Refresh Token 不允许访问业务 API（强制使用 Access Token）
                if (JwtUtil.TOKEN_TYPE_REFRESH.equals(typ)) {
                    log.warn("[DEBUG] refresh token 用于业务 API，拒绝: jti={}", jti);
                    chain.doFilter(request, response);
                    return;
                }
                // 黑名单检查（登出/撤销的 token）
                if (jti != null && blacklist.isRevoked(jti)) {
                    log.warn("[DEBUG] token 已被撤销: jti={}", jti);
                    chain.doFilter(request, response);
                    return;
                }

                Long userId = claims.get(JwtUtil.CLAIM_USER_ID, Long.class);
                String role = claims.get(JwtUtil.CLAIM_ROLE, String.class);
                String clientType = claims.get(JwtUtil.CLAIM_CLIENT_TYPE, String.class);

                if (userId != null) {
                    // 1) ThreadLocal
                    UserContext.PrincipalUser principal = new UserContext.PrincipalUser(
                            userId, role, clientType, jti);
                    UserContext.set(principal);

                    // 2) SecurityContext（@PreAuthorize 走这里）
                    String authority = "ROLE_" + (role == null ? "USER" : role);
                    UsernamePasswordAuthenticationToken auth =
                            new UsernamePasswordAuthenticationToken(
                                    principal, null,
                                    List.of(new SimpleGrantedAuthority(authority)));
                    SecurityContextHolder.getContext().setAuthentication(auth);

                    log.debug("[DEBUG] JWT 解析成功: userId={}, role={}, cli={}",
                            userId, role, clientType);
                }
            } catch (JwtException e) {
                // 解析失败：不主动写 401，让 SecurityFilterChain 判定
                log.warn("[DEBUG] JWT 解析失败: {}", e.getMessage());
            }
        }
        try {
            chain.doFilter(request, response);
        } finally {
            // 防止 ThreadLocal 泄漏（红线 4 - 多租户隔离的链路清洁）
            UserContext.clear();
            SecurityContextHolder.clearContext();
        }
    }
}
