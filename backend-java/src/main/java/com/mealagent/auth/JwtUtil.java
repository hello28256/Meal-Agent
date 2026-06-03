package com.mealagent.auth;

import io.jsonwebtoken.Claims;
import io.jsonwebtoken.JwtException;
import io.jsonwebtoken.Jwts;
import io.jsonwebtoken.security.Keys;
import jakarta.annotation.PostConstruct;
import lombok.extern.slf4j.Slf4j;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

import javax.crypto.SecretKey;
import java.nio.charset.StandardCharsets;
import java.util.Date;
import java.util.UUID;

/**
 * JWT 工具类（按 ADR 0005 §1 - 双 Token + 旋转）
 * <p>
 *  - Access Token：2 小时，含 userId / role / clientType / jti
 *  - Refresh Token：30 天，一次性（每次 refresh 旧 jti 进 Redis 黑名单）
 *  - 算法：HS256（密钥 ≥ 32 字节，从 jwt.secret 读取）
 *  - jti 唯一性：UUID.randomUUID()
 */
@Slf4j
@Component
public class JwtUtil {

    public static final String CLAIM_ROLE = "role";
    public static final String CLAIM_CLIENT_TYPE = "cli";
    public static final String CLAIM_TOKEN_TYPE = "typ";
    public static final String CLAIM_USER_ID = "uid";

    public static final String TOKEN_TYPE_ACCESS = "access";
    public static final String TOKEN_TYPE_REFRESH = "refresh";

    private final String secret;
    private final String issuer;
    private final long accessTtlSeconds;
    private final long refreshTtlSeconds;

    private SecretKey signingKey;

    public JwtUtil(
            @Value("${jwt.secret}") String secret,
            @Value("${jwt.issuer:meal-agent}") String issuer,
            @Value("${jwt.access-token-ttl-seconds:7200}") long accessTtlSeconds,
            @Value("${jwt.refresh-token-ttl-seconds:2592000}") long refreshTtlSeconds
    ) {
        this.secret = secret;
        this.issuer = issuer;
        this.accessTtlSeconds = accessTtlSeconds;
        this.refreshTtlSeconds = refreshTtlSeconds;
    }

    @PostConstruct
    void init() {
        // HS256 要求 ≥ 256 bit (32 字节) 密钥
        byte[] keyBytes = secret.getBytes(StandardCharsets.UTF_8);
        if (keyBytes.length < 32) {
            throw new IllegalStateException(
                    "jwt.secret 必须 ≥ 32 字节（HS256），当前 " + keyBytes.length + " 字节");
        }
        this.signingKey = Keys.hmacShaKeyFor(keyBytes);
        log.info("[DEBUG] JwtUtil 初始化完成: issuer={}, accessTTL={}s, refreshTTL={}s",
                issuer, accessTtlSeconds, refreshTtlSeconds);
    }

    /**
     * 颁发 Access Token。
     */
    public IssuedToken issueAccessToken(long userId, String role, String clientType) {
        return issue(userId, role, clientType, TOKEN_TYPE_ACCESS, accessTtlSeconds);
    }

    /**
     * 颁发 Refresh Token。
     */
    public IssuedToken issueRefreshToken(long userId, String role, String clientType) {
        return issue(userId, role, clientType, TOKEN_TYPE_REFRESH, refreshTtlSeconds);
    }

    private IssuedToken issue(long userId, String role, String clientType, String tokenType, long ttlSeconds) {
        Date now = new Date();
        Date exp = new Date(now.getTime() + ttlSeconds * 1000L);
        String jti = UUID.randomUUID().toString();
        String compact = Jwts.builder()
                .issuer(issuer)
                .subject(String.valueOf(userId))
                .id(jti)
                .issuedAt(now)
                .expiration(exp)
                .claim(CLAIM_USER_ID, userId)
                .claim(CLAIM_ROLE, role)
                .claim(CLAIM_CLIENT_TYPE, clientType)
                .claim(CLAIM_TOKEN_TYPE, tokenType)
                .signWith(signingKey)
                .compact();
        return new IssuedToken(compact, jti, exp);
    }

    /**
     * 解析并校验签名 / 过期。
     * @throws JwtException 签名错误或 token 过期
     */
    public Claims parse(String token) {
        return Jwts.parser()
                .verifyWith(signingKey)
                .requireIssuer(issuer)
                .build()
                .parseSignedClaims(token)
                .getPayload();
    }

    public long getAccessTtlSeconds() {
        return accessTtlSeconds;
    }

    public long getRefreshTtlSeconds() {
        return refreshTtlSeconds;
    }

    /**
     * 颁发的 token + jti + 过期时间。
     */
    public record IssuedToken(String token, String jti, Date expiration) {}
}
