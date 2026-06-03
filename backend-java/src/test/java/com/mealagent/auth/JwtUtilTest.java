package com.mealagent.auth;

import io.jsonwebtoken.Claims;
import io.jsonwebtoken.ExpiredJwtException;
import io.jsonwebtoken.JwtException;
import io.jsonwebtoken.Jwts;
import io.jsonwebtoken.security.Keys;
import io.jsonwebtoken.security.SignatureException;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;

import javax.crypto.SecretKey;
import java.nio.charset.StandardCharsets;
import java.util.Date;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * JwtUtil 单元测试（覆盖 ADR 0005 §1 双 Token 行为）
 * <p>
 * 不依赖 Spring 上下文，直接 new JwtUtil(...) + 手工调 init()。
 */
class JwtUtilTest {

    private static final String SECRET = "test-secret-test-secret-test-secret-32bytes!";
    private static final String ISSUER = "meal-agent-test";
    private static final long ACCESS_TTL = 7200L;
    private static final long REFRESH_TTL = 2592000L;

    private JwtUtil jwtUtil;

    @BeforeEach
    void setUp() {
        jwtUtil = new JwtUtil(SECRET, ISSUER, ACCESS_TTL, REFRESH_TTL);
        jwtUtil.init();
    }

    @Test
    @DisplayName("access token 颁发后能解析，claims 与参数一致")
    void issueAndParseAccessToken() {
        JwtUtil.IssuedToken issued = jwtUtil.issueAccessToken(42L, "USER", "MP");

        assertNotNull(issued.token());
        assertNotNull(issued.jti());
        assertNotNull(issued.expiration());

        Claims claims = jwtUtil.parse(issued.token());
        assertEquals(String.valueOf(42L), claims.getSubject());
        assertEquals(42L, claims.get(JwtUtil.CLAIM_USER_ID, Long.class).longValue());
        assertEquals("USER", claims.get(JwtUtil.CLAIM_ROLE, String.class));
        assertEquals("MP", claims.get(JwtUtil.CLAIM_CLIENT_TYPE, String.class));
        assertEquals(JwtUtil.TOKEN_TYPE_ACCESS, claims.get(JwtUtil.CLAIM_TOKEN_TYPE, String.class));
        assertEquals(issued.jti(), claims.getId());
        assertEquals(ISSUER, claims.getIssuer());

        // 过期时间在 ACCESS_TTL 附近 (允许 ±2s 误差, 这里只校验方向)
        long delta = (issued.expiration().getTime() - claims.getExpiration().getTime()) / 1000;
        assertTrue(Math.abs(delta) < 2, "issued.exp 应与 claims.exp 一致, delta=" + delta);
    }

    @Test
    @DisplayName("refresh token 颁发后 typ=refresh 且 TTL 更长")
    void issueAndParseRefreshToken() {
        JwtUtil.IssuedToken access = jwtUtil.issueAccessToken(7L, "ADMIN", "WEB");
        JwtUtil.IssuedToken refresh = jwtUtil.issueRefreshToken(7L, "ADMIN", "WEB");

        Claims refreshClaims = jwtUtil.parse(refresh.token());
        assertEquals(JwtUtil.TOKEN_TYPE_REFRESH, refreshClaims.get(JwtUtil.CLAIM_TOKEN_TYPE, String.class));
        assertEquals(7L, refreshClaims.get(JwtUtil.CLAIM_USER_ID, Long.class).longValue());
        assertEquals("ADMIN", refreshClaims.get(JwtUtil.CLAIM_ROLE, String.class));
        assertEquals("WEB", refreshClaims.get(JwtUtil.CLAIM_CLIENT_TYPE, String.class));

        // refresh TTL 必须 > access TTL
        long accessTtl = access.expiration().getTime() - System.currentTimeMillis();
        long refreshTtl = refresh.expiration().getTime() - System.currentTimeMillis();
        assertTrue(refreshTtl > accessTtl, "refresh TTL 应当长于 access TTL");
    }

    @Test
    @DisplayName("两次颁发的 jti 唯一")
    void jtiIsUnique() {
        JwtUtil.IssuedToken t1 = jwtUtil.issueAccessToken(1L, "USER", "MP");
        JwtUtil.IssuedToken t2 = jwtUtil.issueAccessToken(1L, "USER", "MP");
        assertNotEquals(t1.jti(), t2.jti(), "jti 必须唯一");
    }

    @Test
    @DisplayName("TTL 配置正确暴露")
    void getTtl() {
        assertEquals(ACCESS_TTL, jwtUtil.getAccessTtlSeconds());
        assertEquals(REFRESH_TTL, jwtUtil.getRefreshTtlSeconds());
    }

    @Test
    @DisplayName("过期 token 抛 ExpiredJwtException")
    void parseExpiredTokenThrows() {
        // 手工构造一个 1 秒前过期的 token
        SecretKey key = Keys.hmacShaKeyFor(SECRET.getBytes(StandardCharsets.UTF_8));
        String expired = Jwts.builder()
                .issuer(ISSUER)
                .subject("1")
                .id("expired-jti")
                .issuedAt(new Date(System.currentTimeMillis() - 10_000))
                .expiration(new Date(System.currentTimeMillis() - 1_000))
                .claim(JwtUtil.CLAIM_USER_ID, 1L)
                .claim(JwtUtil.CLAIM_ROLE, "USER")
                .claim(JwtUtil.CLAIM_CLIENT_TYPE, "MP")
                .claim(JwtUtil.CLAIM_TOKEN_TYPE, JwtUtil.TOKEN_TYPE_ACCESS)
                .signWith(key)
                .compact();

        assertThrows(ExpiredJwtException.class, () -> jwtUtil.parse(expired));
    }

    @Test
    @DisplayName("签名错 (用不同 secret) 抛 SignatureException")
    void parseWithBadSignatureThrows() {
        // 用另一把 key 签发, 但仍用本 util 的 key 校验
        SecretKey otherKey = Keys.hmacShaKeyFor(
                "another-secret-another-secret-another-secret!".getBytes(StandardCharsets.UTF_8));
        String bad = Jwts.builder()
                .issuer(ISSUER)
                .subject("1")
                .id("bad-sig-jti")
                .issuedAt(new Date())
                .expiration(new Date(System.currentTimeMillis() + 60_000))
                .claim(JwtUtil.CLAIM_USER_ID, 1L)
                .claim(JwtUtil.CLAIM_ROLE, "USER")
                .claim(JwtUtil.CLAIM_CLIENT_TYPE, "MP")
                .claim(JwtUtil.CLAIM_TOKEN_TYPE, JwtUtil.TOKEN_TYPE_ACCESS)
                .signWith(otherKey)
                .compact();

        assertThrows(JwtException.class, () -> jwtUtil.parse(bad));
    }

    @Test
    @DisplayName("issuer 不匹配时抛异常")
    void parseWrongIssuerThrows() {
        SecretKey key = Keys.hmacShaKeyFor(SECRET.getBytes(StandardCharsets.UTF_8));
        String wrongIssuer = Jwts.builder()
                .issuer("evil-issuer")
                .subject("1")
                .id("wrong-iss")
                .issuedAt(new Date())
                .expiration(new Date(System.currentTimeMillis() + 60_000))
                .claim(JwtUtil.CLAIM_USER_ID, 1L)
                .claim(JwtUtil.CLAIM_ROLE, "USER")
                .claim(JwtUtil.CLAIM_CLIENT_TYPE, "MP")
                .claim(JwtUtil.CLAIM_TOKEN_TYPE, JwtUtil.TOKEN_TYPE_ACCESS)
                .signWith(key)
                .compact();

        assertThrows(JwtException.class, () -> jwtUtil.parse(wrongIssuer));
    }

    @Test
    @DisplayName("secret 不足 32 字节时 init() 抛 IllegalStateException")
    void initRejectsShortSecret() {
        JwtUtil shortUtil = new JwtUtil("short", ISSUER, ACCESS_TTL, REFRESH_TTL);
        IllegalStateException ex = assertThrows(IllegalStateException.class, shortUtil::init);
        assertTrue(ex.getMessage().contains("32"), "异常信息应说明 32 字节要求");
    }
}
