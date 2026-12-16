package com.zhiyuan.security;

import io.jsonwebtoken.Claims;
import io.jsonwebtoken.JwtException;
import io.jsonwebtoken.Jwts;
import io.jsonwebtoken.security.Keys;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

import javax.crypto.SecretKey;
import java.nio.charset.StandardCharsets;
import java.time.Instant;
import java.util.Date;
import java.util.UUID;

@Component
public class JwtTokenProvider {

    public static final String TOKEN_TYPE_ACCESS = "access";
    public static final String TOKEN_TYPE_REFRESH = "refresh";

    private final SecretKey signingKey;
    private final long accessTtlSeconds;
    private final long refreshTtlSeconds;

    public JwtTokenProvider(
            @Value("${zhiyuan.security.jwt-secret}") String secret,
            @Value("${zhiyuan.security.access-token-ttl-seconds:7200}") long accessTtlSeconds,
            @Value("${zhiyuan.security.refresh-token-ttl-seconds:604800}") long refreshTtlSeconds
    ) {
        if (secret == null || secret.getBytes(StandardCharsets.UTF_8).length < 32) {
            throw new IllegalArgumentException("JWT secret must be at least 32 bytes (256 bits) for HS256");
        }
        this.signingKey = Keys.hmacShaKeyFor(secret.getBytes(StandardCharsets.UTF_8));
        this.accessTtlSeconds = accessTtlSeconds;
        this.refreshTtlSeconds = refreshTtlSeconds;
    }

    public String createAccessToken(AuthenticatedUser user) {
        return buildToken(user, TOKEN_TYPE_ACCESS, accessTtlSeconds);
    }

    public String createRefreshToken(AuthenticatedUser user) {
        return buildToken(user, TOKEN_TYPE_REFRESH, refreshTtlSeconds);
    }

    private String buildToken(AuthenticatedUser user, String tokenType, long ttlSeconds) {
        Instant now = Instant.now();
        Instant exp = now.plusSeconds(ttlSeconds);
        return Jwts.builder()
                .id(UUID.randomUUID().toString())
                .subject(String.valueOf(user.userId()))
                .claim("username", user.username())
                .claim("displayName", user.displayName())
                .claim("role", user.role())
                .claim("type", tokenType)
                .issuedAt(Date.from(now))
                .expiration(Date.from(exp))
                .signWith(signingKey, Jwts.SIG.HS256)
                .compact();
    }

    public Claims parseAndValidate(String token, String expectedType) {
        Claims claims = Jwts.parser()
                .verifyWith(signingKey)
                .build()
                .parseSignedClaims(token)
                .getPayload();
        String actualType = claims.get("type", String.class);
        if (expectedType != null && !expectedType.equals(actualType)) {
            throw new JwtException("Invalid token type: expected " + expectedType + ", got " + actualType);
        }
        return claims;
    }

    public AuthenticatedUser extractUser(Claims claims) {
        Long userId = Long.valueOf(claims.getSubject());
        String username = claims.get("username", String.class);
        String displayName = claims.get("displayName", String.class);
        String role = claims.get("role", String.class);
        return new AuthenticatedUser(
                userId,
                username != null ? username : "",
                displayName != null ? displayName : "",
                role != null ? role : "USER"
        );
    }

    public long getAccessTtlSeconds() {
        return accessTtlSeconds;
    }

    public long getRefreshTtlSeconds() {
        return refreshTtlSeconds;
    }
}
