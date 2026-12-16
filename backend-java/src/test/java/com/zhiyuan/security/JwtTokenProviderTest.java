package com.zhiyuan.security;

import io.jsonwebtoken.Claims;
import io.jsonwebtoken.JwtException;
import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.*;

class JwtTokenProviderTest {

    private static final String TEST_SECRET = "unit-test-jwt-secret-key-with-at-least-32-bytes-length!!";

    @Test
    void createAndParseAccessToken_preservesUserClaims() {
        JwtTokenProvider provider = new JwtTokenProvider(TEST_SECRET, 3600, 86400);
        AuthenticatedUser user = new AuthenticatedUser(1004L, "admin", "系统管理员", "ADMIN");

        String token = provider.createAccessToken(user);
        Claims claims = provider.parseAndValidate(token, JwtTokenProvider.TOKEN_TYPE_ACCESS);
        AuthenticatedUser extracted = provider.extractUser(claims);

        assertEquals(1004L, extracted.userId());
        assertEquals("admin", extracted.username());
        assertEquals("系统管理员", extracted.displayName());
        assertEquals("ADMIN", extracted.role());
        assertTrue(extracted.isAdmin());
        assertNotNull(claims.getId());
    }

    @Test
    void refreshToken_rejectedWhenAccessTokenExpected() {
        JwtTokenProvider provider = new JwtTokenProvider(TEST_SECRET, 3600, 86400);
        AuthenticatedUser user = new AuthenticatedUser(1001L, "xiaoming", "小明", "USER");

        String refreshToken = provider.createRefreshToken(user);

        assertThrows(JwtException.class, () ->
                provider.parseAndValidate(refreshToken, JwtTokenProvider.TOKEN_TYPE_ACCESS));
    }

    @Test
    void tamperedToken_rejected() {
        JwtTokenProvider provider = new JwtTokenProvider(TEST_SECRET, 3600, 86400);
        AuthenticatedUser user = new AuthenticatedUser(1001L, "xiaoming", "小明", "USER");

        String token = provider.createAccessToken(user);
        String tampered = token.substring(0, token.length() - 4) + "AAAA";

        assertThrows(JwtException.class, () ->
                provider.parseAndValidate(tampered, JwtTokenProvider.TOKEN_TYPE_ACCESS));
    }

    @Test
    void expiredToken_rejected() {
        JwtTokenProvider provider = new JwtTokenProvider(TEST_SECRET, -10, 86400);
        AuthenticatedUser user = new AuthenticatedUser(1001L, "xiaoming", "小明", "USER");

        String expired = provider.createAccessToken(user);

        assertThrows(JwtException.class, () ->
                provider.parseAndValidate(expired, JwtTokenProvider.TOKEN_TYPE_ACCESS));
    }

    @Test
    void shortSecret_rejectedAtConstruction() {
        assertThrows(IllegalArgumentException.class, () ->
                new JwtTokenProvider("too-short", 3600, 86400));
    }
}
