package com.zhiyuan.service;

import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.data.redis.core.ValueOperations;
import org.springframework.data.redis.core.ZSetOperations;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.core.RowMapper;

import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

@ExtendWith(MockitoExtension.class)
class RateLimitQuotaServiceTest {

    @Mock
    private StringRedisTemplate redisTemplate;
    @Mock
    private JdbcTemplate jdbcTemplate;
    @Mock
    private ValueOperations<String, String> valueOps;
    @Mock
    private ZSetOperations<String, String> zSetOps;

    private RateLimitQuotaService service;

    @BeforeEach
    void setUp() {
        service = new RateLimitQuotaService(redisTemplate, jdbcTemplate);
    }

    @Test
    void getQuotaSummary_usesPerUserDailyTokenLimitFromUsersTable() {
        when(redisTemplate.opsForValue()).thenReturn(valueOps);
        when(redisTemplate.opsForZSet()).thenReturn(zSetOps);
        when(valueOps.get(contains(":1002"))).thenReturn("15000");
        when(valueOps.get(contains(":1003"))).thenReturn("15000");
        when(zSetOps.zCard(anyString())).thenReturn(2L);

        when(jdbcTemplate.query(contains("daily_token_limit"), any(RowMapper.class), eq(1002L)))
                .thenReturn(List.of(20000L));
        when(jdbcTemplate.query(contains("daily_token_limit"), any(RowMapper.class), eq(1003L)))
                .thenReturn(List.of(120000L));

        Map<String, Object> guest = service.getQuotaSummary(1002L);
        Map<String, Object> vip = service.getQuotaSummary(1003L);

        assertEquals(20000L, guest.get("dailyTokenLimit"));
        assertEquals(5000L, guest.get("remainingTokensToday"));
        assertEquals(120000L, vip.get("dailyTokenLimit"));
        assertEquals(105000L, vip.get("remainingTokensToday"));
    }

    @Test
    void checkAndAcquireAiQuota_blocksGuestAt20kNotGlobal60k() {
        when(redisTemplate.opsForValue()).thenReturn(valueOps);
        when(redisTemplate.execute(any(), anyList(), any(Object[].class))).thenReturn(List.of(1L, 1L));
        when(valueOps.get(contains(":1002"))).thenReturn("20000");
        when(jdbcTemplate.query(contains("daily_token_limit"), any(RowMapper.class), eq(1002L)))
                .thenReturn(List.of(20000L));

        Map<String, Object> res = service.checkAndAcquireAiQuota(1002L);

        assertEquals(false, res.get("allowed"));
        assertEquals("DAILY_TOKEN_EXCEEDED", res.get("reason"));
        assertEquals(20000L, res.get("dailyTokenLimit"));
    }
}
