package com.zhiyuan.service;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.core.io.ClassPathResource;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.data.redis.core.script.DefaultRedisScript;
import org.springframework.stereotype.Service;

import java.time.LocalDate;
import java.util.*;

@Service
public class RateLimitQuotaService {
    private static final Logger log = LoggerFactory.getLogger(RateLimitQuotaService.class);
    private static final String RATE_KEY_PREFIX = "zhiyuan:rate:ai:";
    private static final String TOKEN_KEY_PREFIX = "zhiyuan:quota:tokens:";

    private final StringRedisTemplate redisTemplate;
    private final DefaultRedisScript<List> slidingWindowScript;

    @Value("${zhiyuan.ai.rate-limit-per-minute:20}")
    private int rateLimitPerMinute;

    @Value("${zhiyuan.ai.daily-token-limit:60000}")
    private long dailyTokenLimit;

    public RateLimitQuotaService(StringRedisTemplate redisTemplate) {
        this.redisTemplate = redisTemplate;
        this.slidingWindowScript = new DefaultRedisScript<>();
        this.slidingWindowScript.setLocation(new ClassPathResource("lua/sliding_window_rate_limit.lua"));
        this.slidingWindowScript.setResultType(List.class);
    }

    public Map<String, Object> checkAndAcquireAiQuota(Long userId) {
        String rateKey = RATE_KEY_PREFIX + userId;
        long nowMs = System.currentTimeMillis();
        String memberId = nowMs + "-" + UUID.randomUUID().toString().substring(0, 8);

        boolean allowed = true;
        long currentInWindow = 0;
        try {
            @SuppressWarnings("unchecked")
            List<Long> res = redisTemplate.execute(
                    slidingWindowScript,
                    List.of(rateKey),
                    String.valueOf(nowMs),
                    "60000",
                    String.valueOf(rateLimitPerMinute),
                    memberId
            );
            if (res != null && res.size() >= 2) {
                allowed = res.get(0) == 1L;
                currentInWindow = res.get(1);
            }
        } catch (Exception e) {
            log.warn("Redis Lua rate limit check failed (fail-open): {}", e.getMessage());
        }

        long usedTokens = getDailyUsedTokens(userId);
        boolean tokenOk = usedTokens < dailyTokenLimit;

        Map<String, Object> resp = new LinkedHashMap<>();
        resp.put("allowed", allowed && tokenOk);
        resp.put("reason", !allowed ? "RATE_LIMITED" : (!tokenOk ? "DAILY_TOKEN_EXCEEDED" : "OK"));
        resp.put("requestsInWindow", currentInWindow);
        resp.put("rateLimitPerMinute", rateLimitPerMinute);
        resp.put("usedTokensToday", usedTokens);
        resp.put("dailyTokenLimit", dailyTokenLimit);
        return resp;
    }

    public Map<String, Object> getQuotaSummary(Long userId) {
        long usedTokens = getDailyUsedTokens(userId);
        long requestsInWindow = 0;
        try {
            String rateKey = RATE_KEY_PREFIX + userId;
            long nowMs = System.currentTimeMillis();
            redisTemplate.opsForZSet().removeRangeByScore(rateKey, 0, nowMs - 60000);
            Long card = redisTemplate.opsForZSet().zCard(rateKey);
            requestsInWindow = card != null ? card : 0;
        } catch (Exception ignored) {
        }

        Map<String, Object> resp = new LinkedHashMap<>();
        resp.put("userId", userId);
        resp.put("rateLimitPerMinute", rateLimitPerMinute);
        resp.put("requestsInWindow", requestsInWindow);
        resp.put("usedTokensToday", usedTokens);
        resp.put("dailyTokenLimit", dailyTokenLimit);
        resp.put("remainingTokensToday", Math.max(0, dailyTokenLimit - usedTokens));
        return resp;
    }

    private long getDailyUsedTokens(Long userId) {
        try {
            String key = TOKEN_KEY_PREFIX + LocalDate.now() + ":" + userId;
            String val = redisTemplate.opsForValue().get(key);
            return val != null ? Long.parseLong(val) : 0L;
        } catch (Exception e) {
            return 0L;
        }
    }
}
