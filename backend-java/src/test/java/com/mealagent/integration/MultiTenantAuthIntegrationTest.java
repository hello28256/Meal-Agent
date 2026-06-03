package com.mealagent.integration;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.mealagent.auth.JwtUtil;
import com.mealagent.auth.WechatApiClient;
import com.mealagent.user.User;
import com.mealagent.user.UserService;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.redisson.api.RBucket;
import org.redisson.api.RedissonClient;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.autoconfigure.EnableAutoConfiguration;
import org.springframework.boot.autoconfigure.amqp.RabbitAutoConfiguration;
import org.springframework.boot.autoconfigure.data.redis.RedisAutoConfiguration;
import org.springframework.boot.autoconfigure.jdbc.DataSourceAutoConfiguration;
import org.springframework.boot.autoconfigure.orm.jpa.HibernateJpaAutoConfiguration;
import org.springframework.boot.autoconfigure.quartz.QuartzAutoConfiguration;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.mock.mockito.MockBean;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.ComponentScan;
import org.springframework.context.annotation.Configuration;
import org.springframework.context.annotation.FilterType;
import org.springframework.context.annotation.Primary;
import org.springframework.http.MediaType;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.context.TestPropertySource;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.MvcResult;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.web.context.WebApplicationContext;

import java.lang.reflect.Method;
import java.util.Map;
import java.util.Optional;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;
import static org.springframework.security.test.web.servlet.setup.SecurityMockMvcConfigurers.springSecurity;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

/**
 * 多租户鉴权集成测试 (按 ADR 0005 §1 + §4 + 架构红线 #3)。
 * <p>
 * 场景 A:
 *   - 用户 A wx-login → 拿到 access + refresh
 *   - 用户 B wx-login → 拿到不同的 access
 *   - 用 A 的 access 调 /api/v1/users/me 返回 A
 *   - 用 B 的 access 调 /api/v1/users/me 返回 B
 *   - A 的 access 不能访问 B 的资源 (@PreAuthorize 拦截)
 * <p>
 * 设计:用 @SpringBootTest 启动 Spring 上下文(只加载 security/user/auth 模块),
 * 排除 JPA/Redis/RabbitMQ/Quartz/DataSource 自动配置(本环境无 docker),
 * 真实 SecurityFilterChain + JwtAuthFilter + JwtUtil + AuthController + UserController +
 * UserAuthz 全跑通,只 mock 外部依赖 (Redisson / WechatApiClient / UserService)。
 * <p>
 * 关键点:
 *   - wechat.miniapp.appid/secret 从 application.yml 注入,这里用 default 即可
 *   - JWT secret 用 32+ 字节固定串(单元测试也是这个)
 */
@SpringBootTest(
        classes = MultiTenantAuthIntegrationTest.TestApp.class,
        webEnvironment = SpringBootTest.WebEnvironment.MOCK
)
@TestPropertySource(properties = {
        "spring.main.allow-bean-definition-overriding=true",
        "wechat.miniapp.appid=dev_appid",
        "wechat.miniapp.secret=dev_secret",
        "wechat.code-replay-window-seconds=30",
        "redisson.address=localhost:6379",
        "jwt.secret=test-secret-test-secret-test-secret-32bytes!",
        "jwt.issuer=meal-agent-test"
})
@ActiveProfiles("test")
class MultiTenantAuthIntegrationTest {

    /**
     * 测试用 Spring 配置:精确控制要加载哪些 bean,关闭不需要的 auto-config。
     * <p>
     * 只扫描 com.mealagent.security / com.mealagent.user / com.mealagent.auth 这三个包,
     * 排除 order / schedule / pool / common / api 等模块(它们依赖 JPA/Redis/RabbitMQ/Quartz)。
     */
    @Configuration
    @EnableAutoConfiguration(exclude = {
            DataSourceAutoConfiguration.class,
            HibernateJpaAutoConfiguration.class,
            RedisAutoConfiguration.class,
            RabbitAutoConfiguration.class,
            QuartzAutoConfiguration.class
    })
    @ComponentScan(
            basePackages = {
                    "com.mealagent.security",
                    "com.mealagent.user",
                    "com.mealagent.auth"
            },
            useDefaultFilters = false,
            includeFilters = {
                    @ComponentScan.Filter(type = FilterType.ANNOTATION,
                            value = org.springframework.stereotype.Component.class),
                    @ComponentScan.Filter(type = FilterType.ANNOTATION,
                            value = org.springframework.stereotype.Service.class),
                    @ComponentScan.Filter(type = FilterType.ANNOTATION,
                            value = org.springframework.stereotype.Repository.class),
                    @ComponentScan.Filter(type = FilterType.ANNOTATION,
                            value = org.springframework.web.bind.annotation.RestController.class),
                    @ComponentScan.Filter(type = FilterType.ANNOTATION,
                            value = org.springframework.context.annotation.Configuration.class)
            }
    )
    static class TestApp {

        @Bean
        @Primary
        public JwtUtil jwtUtil() throws Exception {
            JwtUtil util = new JwtUtil(
                    "test-secret-test-secret-test-secret-32bytes!",
                    "meal-agent-test",
                    7200L,
                    2592000L
            );
            Method init = JwtUtil.class.getDeclaredMethod("init");
            init.setAccessible(true);
            init.invoke(util);
            return util;
        }

        @Bean
        @Primary
        public WechatApiClient wechatApiClient() {
            return mock(WechatApiClient.class);
        }

        @Bean
        @Primary
        public UserService userService() {
            return mock(UserService.class);
        }

        @Bean
        @Primary
        public RedissonClient redissonClient() {
            return mock(RedissonClient.class);
        }
    }

    @Autowired
    private WebApplicationContext wac;
    @Autowired
    private JwtUtil jwtUtil;
    @MockBean
    private WechatApiClient wechatApi;
    @MockBean
    private UserService userService;
    @MockBean
    private RedissonClient redisson;

    private MockMvc mockMvc;

    @BeforeEach
    void setUp() {
        // 1) Redisson bucket mock
        @SuppressWarnings("unchecked")
        RBucket<Object> bucket = mock(RBucket.class);
        when(bucket.setIfAbsent(anyString(), any())).thenReturn(true);
        when(redisson.getBucket(anyString())).thenReturn((RBucket) bucket);

        // 2) UserService mock
        User userA = User.builder()
                .id(101L)
                .unionid("union_A")
                .miniappOpenid("openid_A")
                .nickname("Alice")
                .role(User.Role.USER)
                .status(User.Status.ACTIVE)
                .build();
        User userB = User.builder()
                .id(202L)
                .unionid("union_B")
                .miniappOpenid("openid_B")
                .nickname("Bob")
                .role(User.Role.USER)
                .status(User.Status.ACTIVE)
                .build();
        when(userService.wxLogin(eq("code_A"), any(), any())).thenReturn(userA);
        when(userService.wxLogin(eq("code_B"), any(), any())).thenReturn(userB);
        when(userService.findById(101L)).thenReturn(Optional.of(userA));
        when(userService.findById(202L)).thenReturn(Optional.of(userB));

        // 3) WechatApiClient mock
        WechatApiClient.Code2SessionResponse respA = new WechatApiClient.Code2SessionResponse();
        respA.setOpenid("openid_A");
        respA.setUnionid("union_A");
        when(wechatApi.code2Session("code_A")).thenReturn(respA);
        WechatApiClient.Code2SessionResponse respB = new WechatApiClient.Code2SessionResponse();
        respB.setOpenid("openid_B");
        respB.setUnionid("union_B");
        when(wechatApi.code2Session("code_B")).thenReturn(respB);

        // 4) MockMvc with security
        mockMvc = MockMvcBuilders.webAppContextSetup(wac)
                .apply(springSecurity())
                .build();
    }

    // =====================================================================
    // 场景 A.1: 用户 A / B wx-login
    // =====================================================================

    @Test
    @DisplayName("场景A.1: 用户A wx-login 拿到 access + refresh, claims 正确")
    void userA_wxLogin_returnsTokens() throws Exception {
        String body = "{\"code\":\"code_A\",\"clientType\":\"MP\"}";

        MvcResult result = mockMvc.perform(
                        org.springframework.test.web.servlet.request.MockMvcRequestBuilders
                                .post("/api/v1/auth/wx-login")
                                .contentType(MediaType.APPLICATION_JSON)
                                .content(body))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.code").value(0))
                .andExpect(jsonPath("$.data.userId").value(101))
                .andExpect(jsonPath("$.data.clientType").value("MP"))
                .andReturn();

        @SuppressWarnings("unchecked")
        Map<String, Object> resp = new ObjectMapper()
                .readValue(result.getResponse().getContentAsString(), Map.class);
        @SuppressWarnings("unchecked")
        Map<String, Object> data = (Map<String, Object>) resp.get("data");
        String accessA = (String) data.get("accessToken");
        String refreshA = (String) data.get("refreshToken");

        assertNotNull(accessA);
        assertNotNull(refreshA);
        var claims = jwtUtil.parse(accessA);
        assertEquals(101L, claims.get(JwtUtil.CLAIM_USER_ID, Long.class).longValue());
        assertEquals("MP", claims.get(JwtUtil.CLAIM_CLIENT_TYPE, String.class));
    }

    @Test
    @DisplayName("场景A.1: 用户B wx-login 拿到不同的 access, userId=202")
    void userB_wxLogin_returnsDifferentTokens() throws Exception {
        String body = "{\"code\":\"code_B\",\"clientType\":\"MP\"}";

        MvcResult result = mockMvc.perform(
                        org.springframework.test.web.servlet.request.MockMvcRequestBuilders
                                .post("/api/v1/auth/wx-login")
                                .contentType(MediaType.APPLICATION_JSON)
                                .content(body))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.data.userId").value(202))
                .andReturn();

        @SuppressWarnings("unchecked")
        Map<String, Object> resp = new ObjectMapper()
                .readValue(result.getResponse().getContentAsString(), Map.class);
        @SuppressWarnings("unchecked")
        Map<String, Object> data = (Map<String, Object>) resp.get("data");
        String accessB = (String) data.get("accessToken");

        var claims = jwtUtil.parse(accessB);
        assertEquals(202L, claims.get(JwtUtil.CLAIM_USER_ID, Long.class).longValue());
    }

    // =====================================================================
    // 场景 A.2: 用 access 调 /api/v1/users/me → 返回对应用户
    // =====================================================================

    @Test
    @DisplayName("场景A.2: 用户A 的 access 调 /me → 返回 id=101, nickname=Alice")
    void userA_token_calls_me_returns_own_user() throws Exception {
        String accessA = issueAccessFor(101L, "USER", "MP");
        mockMvc.perform(get("/api/v1/users/me")
                        .header("Authorization", "Bearer " + accessA))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.code").value(0))
                .andExpect(jsonPath("$.data.id").value(101))
                .andExpect(jsonPath("$.data.nickname").value("Alice"));
    }

    @Test
    @DisplayName("场景A.2: 用户B 的 access 调 /me → 返回 id=202, nickname=Bob")
    void userB_token_calls_me_returns_own_user() throws Exception {
        String accessB = issueAccessFor(202L, "USER", "MP");
        mockMvc.perform(get("/api/v1/users/me")
                        .header("Authorization", "Bearer " + accessB))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.data.id").value(202))
                .andExpect(jsonPath("$.data.nickname").value("Bob"));
    }

    @Test
    @DisplayName("场景A.3: 不同用户 access token 互不重合(不同 jti + 不同 userId)")
    void different_users_tokens_have_different_jti() {
        JwtUtil.IssuedToken a = jwtUtil.issueAccessToken(101L, "USER", "MP");
        JwtUtil.IssuedToken b = jwtUtil.issueAccessToken(202L, "USER", "MP");
        assertNotEquals(a.jti(), b.jti());
        assertNotEquals(a.token(), b.token());
    }

    @Test
    @DisplayName("场景A.4: 无 access token 调 /me → 401")
    void no_token_returns_401() throws Exception {
        mockMvc.perform(get("/api/v1/users/me"))
                .andExpect(status().isUnauthorized());
    }

    @Test
    @DisplayName("场景A.5: refresh token 用于业务 API → 401 (拒绝)")
    void refresh_token_rejected_for_business_api() throws Exception {
        JwtUtil.IssuedToken refresh = jwtUtil.issueRefreshToken(101L, "USER", "MP");
        mockMvc.perform(get("/api/v1/users/me")
                        .header("Authorization", "Bearer " + refresh.token()))
                .andExpect(status().isUnauthorized());
    }

    @Test
    @DisplayName("场景A.6: 篡改的 token 签名 → 401")
    void tampered_token_returns_401() throws Exception {
        String bad = "eyJhbGciOiJIUzI1NiJ9.tampered.tampered";
        mockMvc.perform(get("/api/v1/users/me")
                        .header("Authorization", "Bearer " + bad))
                .andExpect(status().isUnauthorized());
    }

    // =====================================================================
    // 场景 A.7: @PreAuthorize 多租户隔离 (红线 #3)
    // =====================================================================

    @Test
    @DisplayName("场景A.7: @PreAuthorize 多租户隔离 (红线 #3) — UserAuthz.canAccess")
    void user_authz_enforces_tenant_isolation(@Autowired com.mealagent.security.UserAuthz authz) {
        assertNotNull(authz);

        // 模拟 context: 用户A
        com.mealagent.user.UserContext.PrincipalUser paA =
                new com.mealagent.user.UserContext.PrincipalUser(101L, "USER", "MP", "jti_a");
        com.mealagent.user.UserContext.set(paA);
        try {
            org.junit.jupiter.api.Assertions.assertTrue(authz.canAccess(101L));
            org.junit.jupiter.api.Assertions.assertFalse(authz.canAccess(202L));
            org.junit.jupiter.api.Assertions.assertFalse(authz.canAccess(null));
        } finally {
            com.mealagent.user.UserContext.clear();
        }

        // 模拟 context: 用户B
        com.mealagent.user.UserContext.PrincipalUser paB =
                new com.mealagent.user.UserContext.PrincipalUser(202L, "USER", "MP", "jti_b");
        com.mealagent.user.UserContext.set(paB);
        try {
            org.junit.jupiter.api.Assertions.assertTrue(authz.canAccess(202L));
            org.junit.jupiter.api.Assertions.assertFalse(authz.canAccess(101L));
        } finally {
            com.mealagent.user.UserContext.clear();
        }

        // 模拟 context: ADMIN
        com.mealagent.user.UserContext.PrincipalUser paAdmin =
                new com.mealagent.user.UserContext.PrincipalUser(999L, "ADMIN", "WEB", "jti_admin");
        com.mealagent.user.UserContext.set(paAdmin);
        try {
            org.junit.jupiter.api.Assertions.assertTrue(authz.canAccess(101L));
            org.junit.jupiter.api.Assertions.assertTrue(authz.canAccess(202L));
            org.junit.jupiter.api.Assertions.assertTrue(authz.canAccess(999L));
        } finally {
            com.mealagent.user.UserContext.clear();
        }
    }

    // =====================================================================
    // 场景 A.8: 端到端 — A 调 /me 始终拿到 A
    // =====================================================================

    @Test
    @DisplayName("场景A.8: 端到端 — A 的 token 永远只能拿到 A 的信息(不会泄露)")
    void e2e_user_isolation_via_token_claims_only() throws Exception {
        String accessA = issueAccessFor(101L, "USER", "MP");

        for (int i = 0; i < 3; i++) {
            mockMvc.perform(get("/api/v1/users/me")
                            .header("Authorization", "Bearer " + accessA))
                    .andExpect(status().isOk())
                    .andExpect(jsonPath("$.data.id").value(101));
        }
    }

    // -----------------------------------------------------------------
    // helpers
    // -----------------------------------------------------------------

    private String issueAccessFor(long userId, String role, String clientType) {
        return jwtUtil.issueAccessToken(userId, role, clientType).token();
    }
}
