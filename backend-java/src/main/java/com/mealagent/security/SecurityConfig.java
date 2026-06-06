package com.mealagent.security;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.mealagent.common.ApiResponse;
import jakarta.servlet.http.HttpServletResponse;
import lombok.RequiredArgsConstructor;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.http.MediaType;
import org.springframework.security.config.annotation.method.configuration.EnableMethodSecurity;
import org.springframework.security.config.annotation.web.builders.HttpSecurity;
import org.springframework.security.config.annotation.web.configurers.AbstractHttpConfigurer;
import org.springframework.security.config.http.SessionCreationPolicy;
import org.springframework.security.web.SecurityFilterChain;
import org.springframework.security.web.authentication.UsernamePasswordAuthenticationFilter;

/**
 * Spring Security 6 配置（按 ADR 0005 §1）
 * <p>
 *  - 不再用 WebSecurityConfigurerAdapter
 *  - SecurityFilterChain Bean
 *  - 无状态：SessionCreationPolicy.STATELESS
 *  - 放行 /api/v1/auth/* 与 /api/v1/health
 *  - JwtAuthFilter 插在 UsernamePasswordAuthenticationFilter 之前
 *  - 401/403 返回统一壳 ApiResponse
 */
@Configuration
@EnableMethodSecurity
@RequiredArgsConstructor
public class SecurityConfig {

    private final JwtAuthFilter jwtAuthFilter;
    private final ObjectMapper objectMapper;

    @Bean
    public SecurityFilterChain filterChain(HttpSecurity http) throws Exception {
        http
                .csrf(AbstractHttpConfigurer::disable)
                .cors(AbstractHttpConfigurer::disable)
                .sessionManagement(s -> s.sessionCreationPolicy(SessionCreationPolicy.STATELESS))
                .authorizeHttpRequests(auth -> auth
                        .requestMatchers(
                                "/api/v1/auth/**",
                                "/api/v1/health",
                                "/api/v1/billing/plans",
                                // agent-python 启动时拉活跃租户列表 — 仅返回 user_id, 无敏感信息
                                // TODO(生产): 加 service token 或 IP 白名单
                                "/api/v1/users/active",
                                // 微信支付 / 退款回调: 验签在 Controller 内部, 此处放行 HTTP 调用
                                "/api/v1/orders/pay/callback",
                                "/api/v1/orders/refund/callback",
                                "/error"
                        ).permitAll()
                        .anyRequest().authenticated()
                )
                .exceptionHandling(eh -> eh
                        .authenticationEntryPoint((req, resp, ex) -> writeJsonError(
                                resp, HttpServletResponse.SC_UNAUTHORIZED, 401, "未认证或 token 失效"))
                        .accessDeniedHandler((req, resp, ex) -> writeJsonError(
                                resp, HttpServletResponse.SC_FORBIDDEN, 403, "无权限访问"))
                )
                .addFilterBefore(jwtAuthFilter, UsernamePasswordAuthenticationFilter.class);

        return http.build();
    }

    private void writeJsonError(HttpServletResponse resp, int httpStatus, int code, String msg)
            throws java.io.IOException {
        resp.setStatus(httpStatus);
        resp.setContentType(MediaType.APPLICATION_JSON_VALUE);
        resp.setCharacterEncoding("UTF-8");
        resp.getWriter().write(objectMapper.writeValueAsString(ApiResponse.error(code, msg)));
    }
}
