package com.zhiyuan.service;

import com.zhiyuan.dto.AuthDtos.LoginRequest;
import com.zhiyuan.dto.AuthDtos.RegisterRequest;
import com.zhiyuan.entity.User;
import com.zhiyuan.repository.UserRepository;
import com.zhiyuan.security.AuthenticatedUser;
import com.zhiyuan.security.JwtAuthenticationFilter;
import com.zhiyuan.security.JwtTokenProvider;
import io.jsonwebtoken.Claims;
import io.jsonwebtoken.JwtException;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.http.HttpStatus;
import org.springframework.security.crypto.password.PasswordEncoder;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.server.ResponseStatusException;

import java.time.Duration;
import java.time.Instant;
import java.time.OffsetDateTime;
import java.util.LinkedHashMap;
import java.util.Map;

@Service
public class AuthService {
    private static final Logger log = LoggerFactory.getLogger(AuthService.class);
    private static final String LOGIN_FAIL_PREFIX = "zhiyuan:auth:login_fail:";
    private static final int MAX_LOGIN_FAILS = 10;
    private static final Duration LOGIN_LOCK_WINDOW = Duration.ofMinutes(15);

    private final UserRepository userRepository;
    private final PasswordEncoder passwordEncoder;
    private final JwtTokenProvider jwtTokenProvider;
    private final StringRedisTemplate redisTemplate;
    private final CourseService courseService;
    private final OutboxService outboxService;

    public AuthService(
            UserRepository userRepository,
            PasswordEncoder passwordEncoder,
            JwtTokenProvider jwtTokenProvider,
            StringRedisTemplate redisTemplate,
            CourseService courseService,
            OutboxService outboxService
    ) {
        this.userRepository = userRepository;
        this.passwordEncoder = passwordEncoder;
        this.jwtTokenProvider = jwtTokenProvider;
        this.redisTemplate = redisTemplate;
        this.courseService = courseService;
        this.outboxService = outboxService;
    }

    @Transactional
    public Map<String, Object> register(RegisterRequest req, String clientIp) {
        String normalizedUsername = req.username().trim().toLowerCase();
        if (userRepository.existsByUsername(normalizedUsername)) {
            throw new ResponseStatusException(HttpStatus.CONFLICT, "该用户名已被注册");
        }

        String displayName = (req.displayName() != null && !req.displayName().isBlank())
                ? req.displayName().trim()
                : normalizedUsername;

        User user = new User();
        user.setUsername(normalizedUsername);
        user.setDisplayName(displayName);
        user.setPasswordHash(passwordEncoder.encode(req.password()));
        user.setRole("USER");
        user.setVipLevel(0);
        user.setDailyTokenLimit(60000L);
        user.setStatus("ACTIVE");
        user.setCreatedAt(OffsetDateTime.now());
        user.setUpdatedAt(OffsetDateTime.now());
        User saved = userRepository.save(user);

        outboxService.recordAudit(saved.getId(), "USER_REGISTERED", "USER", saved.getId(), Map.of("ip", clientIp));
        log.info("Registered new user id={} username={}", saved.getId(), saved.getUsername());
        return issueTokenBundle(saved);
    }

    public Map<String, Object> login(LoginRequest req, String clientIp) {
        String normalizedUsername = req.username().trim().toLowerCase();
        String failKey = LOGIN_FAIL_PREFIX + normalizedUsername + ":" + clientIp;
        checkLoginRateLimit(failKey);

        User user = userRepository.findByUsername(normalizedUsername).orElse(null);
        if (user == null || user.getPasswordHash() == null || user.getPasswordHash().isBlank()
                || !passwordEncoder.matches(req.password(), user.getPasswordHash())) {
            recordLoginFailure(failKey);
            throw new ResponseStatusException(HttpStatus.UNAUTHORIZED, "用户名或密码错误");
        }

        if (!"ACTIVE".equalsIgnoreCase(user.getStatus())) {
            throw new ResponseStatusException(HttpStatus.FORBIDDEN, "当前账号已被停用，请联系管理员");
        }

        clearLoginFailures(failKey);
        outboxService.recordAudit(user.getId(), "USER_LOGIN", "USER", user.getId(), Map.of("ip", clientIp));
        return issueTokenBundle(user);
    }

    public Map<String, Object> refresh(String refreshToken) {
        Claims claims;
        try {
            claims = jwtTokenProvider.parseAndValidate(refreshToken, JwtTokenProvider.TOKEN_TYPE_REFRESH);
        } catch (JwtException | IllegalArgumentException ex) {
            throw new ResponseStatusException(HttpStatus.UNAUTHORIZED, "刷新令牌无效或已过期，请重新登录");
        }

        String jti = claims.getId();
        if (isBlacklisted(jti)) {
            throw new ResponseStatusException(HttpStatus.UNAUTHORIZED, "刷新令牌已失效，请重新登录");
        }

        Long userId = Long.valueOf(claims.getSubject());
        User user = userRepository.findById(userId)
                .orElseThrow(() -> new ResponseStatusException(HttpStatus.UNAUTHORIZED, "用户不存在或已停用"));
        if (!"ACTIVE".equalsIgnoreCase(user.getStatus())) {
            throw new ResponseStatusException(HttpStatus.FORBIDDEN, "当前账号已被停用");
        }

        // Rotate refresh token: blacklist old refresh token
        blacklistTokenClaims(claims);
        return issueTokenBundle(user);
    }

    public Map<String, Object> logout(AuthenticatedUser principal, String accessToken, String refreshToken) {
        if (accessToken != null && !accessToken.isBlank()) {
            try {
                Claims accessClaims = jwtTokenProvider.parseAndValidate(accessToken, JwtTokenProvider.TOKEN_TYPE_ACCESS);
                blacklistTokenClaims(accessClaims);
            } catch (Exception ignored) {
            }
        }
        if (refreshToken != null && !refreshToken.isBlank()) {
            try {
                Claims refreshClaims = jwtTokenProvider.parseAndValidate(refreshToken, JwtTokenProvider.TOKEN_TYPE_REFRESH);
                blacklistTokenClaims(refreshClaims);
            } catch (Exception ignored) {
            }
        }
        if (principal != null) {
            outboxService.recordAudit(principal.userId(), "USER_LOGOUT", "USER", principal.userId(), Map.of());
        }
        return Map.of("ok", true);
    }

    public Map<String, Object> getCurrentUserProfile(AuthenticatedUser principal) {
        User user = userRepository.findById(principal.userId())
                .orElseThrow(() -> new ResponseStatusException(HttpStatus.NOT_FOUND, "用户不存在"));
        return buildUserProfile(user);
    }

    private Map<String, Object> issueTokenBundle(User user) {
        AuthenticatedUser authUser = new AuthenticatedUser(
                user.getId(),
                user.getUsername(),
                user.getDisplayName(),
                user.getRole()
        );
        String accessToken = jwtTokenProvider.createAccessToken(authUser);
        String refreshToken = jwtTokenProvider.createRefreshToken(authUser);

        Map<String, Object> resp = new LinkedHashMap<>();
        resp.put("accessToken", accessToken);
        resp.put("refreshToken", refreshToken);
        resp.put("tokenType", "Bearer");
        resp.put("expiresIn", jwtTokenProvider.getAccessTtlSeconds());
        resp.put("user", buildUserProfile(user));
        return resp;
    }

    private Map<String, Object> buildUserProfile(User user) {
        Map<String, Object> profile = new LinkedHashMap<>();
        profile.put("userId", user.getId());
        profile.put("username", user.getUsername());
        profile.put("displayName", user.getDisplayName());
        profile.put("role", user.getRole());
        profile.put("vipLevel", user.getVipLevel());
        profile.put("dailyTokenLimit", user.getDailyTokenLimit());
        profile.put("purchasedCourseIds", courseService.getPurchasedCourseIds(user.getId()));
        return profile;
    }

    private void checkLoginRateLimit(String key) {
        try {
            String val = redisTemplate.opsForValue().get(key);
            if (val != null && Long.parseLong(val) >= MAX_LOGIN_FAILS) {
                throw new ResponseStatusException(HttpStatus.TOO_MANY_REQUESTS, "登录失败次数过多，请 15 分钟后再试");
            }
        } catch (ResponseStatusException e) {
            throw e;
        } catch (Exception e) {
            log.warn("Redis login rate-limit check skipped: {}", e.getMessage());
        }
    }

    private void recordLoginFailure(String key) {
        try {
            Long count = redisTemplate.opsForValue().increment(key);
            if (count != null && count == 1L) {
                redisTemplate.expire(key, LOGIN_LOCK_WINDOW);
            }
        } catch (Exception e) {
            log.warn("Redis login failure counter skipped: {}", e.getMessage());
        }
    }

    private void clearLoginFailures(String key) {
        try {
            redisTemplate.delete(key);
        } catch (Exception ignored) {
        }
    }

    private boolean isBlacklisted(String jti) {
        if (jti == null || jti.isBlank()) return false;
        try {
            return Boolean.TRUE.equals(redisTemplate.hasKey(JwtAuthenticationFilter.BLACKLIST_KEY_PREFIX + jti));
        } catch (Exception e) {
            return false;
        }
    }

    private void blacklistTokenClaims(Claims claims) {
        String jti = claims.getId();
        if (jti == null || jti.isBlank() || claims.getExpiration() == null) return;
        long remainSeconds = Duration.between(Instant.now(), claims.getExpiration().toInstant()).getSeconds();
        if (remainSeconds <= 0) return;
        try {
            redisTemplate.opsForValue().set(
                    JwtAuthenticationFilter.BLACKLIST_KEY_PREFIX + jti,
                    "1",
                    Duration.ofSeconds(remainSeconds)
            );
        } catch (Exception e) {
            log.warn("Failed to blacklist JWT jti={}: {}", jti, e.getMessage());
        }
    }
}
