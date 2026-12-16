package com.zhiyuan.service;

import com.zhiyuan.repository.UserLessonProgressRepository;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.ArgumentCaptor;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;
import org.springframework.dao.DataIntegrityViolationException;
import org.springframework.data.redis.RedisConnectionFailureException;
import org.springframework.data.redis.core.HashOperations;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.data.redis.core.ValueOperations;
import org.springframework.data.redis.core.script.RedisScript;
import org.springframework.jdbc.core.BatchPreparedStatementSetter;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.TransactionStatus;

import java.sql.PreparedStatement;
import java.time.Duration;
import java.time.OffsetDateTime;
import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

@ExtendWith(MockitoExtension.class)
class ProgressHeartbeatServiceTest {

    @Mock
    private StringRedisTemplate redisTemplate;
    @Mock
    private UserLessonProgressRepository progressRepository;
    @Mock
    private JdbcTemplate jdbcTemplate;
    @Mock
    private PlatformTransactionManager transactionManager;
    @Mock
    private HashOperations<String, Object, Object> hashOps;
    @Mock
    private ValueOperations<String, String> valueOps;
    @Mock
    private TransactionStatus txStatus;

    private ProgressHeartbeatService service;

    @BeforeEach
    void setUp() {
        service = new ProgressHeartbeatService(redisTemplate, progressRepository, jdbcTemplate, transactionManager);
    }

    @Test
    void recordHeartbeat_fallsBackToDirectDbUpsertWhenRedisDown() {
        when(redisTemplate.execute(any(RedisScript.class), anyList(), any(Object[].class)))
                .thenThrow(new RedisConnectionFailureException("offline"));

        Map<String, Object> result = service.recordHeartbeat(1001L, 1L, 101L, 55, "缓存击穿", 15, 1765843200000L);

        assertEquals(true, result.get("ok"));
        assertEquals(55, result.get("readPercent"));
        assertEquals(55, result.get("latestReadPercent"));
        verify(jdbcTemplate, times(1)).update(
                contains("latest_read_percent"),
                eq(1001L), eq(1L), eq(101L), eq(55), eq(55), eq("缓存击穿"), eq(15), eq(false), any(OffsetDateTime.class), eq(15)
        );
    }

    @Test
    void flushDirtyProgress_isolatesPoisonPillRowAndPersistsValidRows() {
        when(redisTemplate.opsForValue()).thenReturn(valueOps);
        when(redisTemplate.opsForHash()).thenReturn(hashOps);
        when(transactionManager.getTransaction(any())).thenReturn(txStatus);

        when(valueOps.setIfAbsent(eq("zhiyuan:lock:progress:flush"), anyString(), any(Duration.class)))
                .thenReturn(true);
        // A previous process has already frozen the batch.
        when(hashOps.values("progress:v2:processing")).thenReturn(List.of(
                """
                {"token":"00000000-0000-0000-0000-000000000001","userId":1001,"courseId":1,"lessonId":101,"readPercent":80,"latestReadPercent":40,"activeHeading":"test","staySeconds":15,"updatedAt":"2026-12-16T00:00:00Z","eventTimeMs":1765843200000}
                """,
                """
                {"token":"00000000-0000-0000-0000-000000000002","userId":9999,"courseId":99,"lessonId":999,"readPercent":10,"latestReadPercent":10,"staySeconds":15,"updatedAt":"2026-12-16T00:00:00Z","eventTimeMs":1765843200000}
                """));

        when(jdbcTemplate.batchUpdate(anyString(), any(BatchPreparedStatementSetter.class)))
                .thenAnswer(inv -> {
                    BatchPreparedStatementSetter setter = inv.getArgument(1);
                    if (setter.getBatchSize() == 2) {
                        throw new DataIntegrityViolationException("FK violation on 9999:999");
                    }
                    PreparedStatement ps = mock(PreparedStatement.class);
                    final long[] capturedUser = new long[1];
                    doAnswer(a -> {
                        if (Integer.valueOf(2).equals(a.getArgument(0))) {
                            capturedUser[0] = a.getArgument(1);
                        }
                        return null;
                    }).when(ps).setLong(anyInt(), anyLong());
                    setter.setValues(ps, 0);
                    if (capturedUser[0] == 9999L) {
                        throw new DataIntegrityViolationException("Poison row 9999:999");
                    }
                    return new int[]{1};
                });

        int flushed = service.flushDirtyProgressToDatabase();

        assertEquals(1, flushed);
        verify(hashOps).put(eq("progress:v2:processing:rejected"), anyString(), anyString());
        verify(valueOps).increment("zhiyuan:metrics:heartbeat:v2:db_flushes", 1);
        verify(redisTemplate, atLeastOnce()).execute(any(), eq(List.of("zhiyuan:lock:progress:flush")), any());
    }

    @Test
    void cacheExpiryAndSeparation_usesAdditiveStaySecondsAndSeparateLatestPosition() throws Exception {
        when(redisTemplate.opsForValue()).thenReturn(valueOps);
        when(redisTemplate.opsForHash()).thenReturn(hashOps);
        when(transactionManager.getTransaction(any())).thenReturn(txStatus);
        when(valueOps.setIfAbsent(eq("zhiyuan:lock:progress:flush"), anyString(), any(Duration.class))).thenReturn(true);
        // Simulate snapshot expired after 7 days (DB already has 420s), user reads 15s at scroll 35% while max was 90%
        when(hashOps.values("progress:v2:processing")).thenReturn(List.of(
                """
                {"token":"11111111-1111-1111-1111-111111111111","userId":1001,"courseId":1,"lessonId":101,"readPercent":90,"latestReadPercent":35,"activeHeading":"回看小节","staySeconds":15,"updatedAt":"2026-12-16T08:00:00Z","eventTimeMs":1765872000000}
                """));

        ArgumentCaptor<String> sqlCaptor = ArgumentCaptor.forClass(String.class);
        ArgumentCaptor<BatchPreparedStatementSetter> setterCaptor = ArgumentCaptor.forClass(BatchPreparedStatementSetter.class);
        when(jdbcTemplate.batchUpdate(sqlCaptor.capture(), setterCaptor.capture())).thenReturn(new int[]{1});

        int flushed = service.flushDirtyProgressToDatabase();

        assertEquals(1, flushed);
        String sql = sqlCaptor.getValue();
        // Additive stay_seconds (never GREATEST), separates read_percent (max) from latest_read_percent (event-time ordered)
        assertTrue(sql.contains("stay_seconds = p.stay_seconds + EXCLUDED.stay_seconds"));
        assertTrue(sql.contains("read_percent = GREATEST(p.read_percent, EXCLUDED.read_percent)"));
        assertTrue(sql.contains("latest_read_percent = CASE WHEN EXCLUDED.last_read_at >= p.last_read_at"));
        assertTrue(sql.contains("INSERT INTO progress_receipts(token)"));

        PreparedStatement ps = mock(PreparedStatement.class);
        setterCaptor.getValue().setValues(ps, 0);
        verify(ps).setInt(5, 90);  // historical max read_percent
        verify(ps).setInt(6, 35);  // latest_read_percent
        verify(ps).setInt(8, 15);  // additive delta stay_seconds
    }

    @Test
    void restartAfterDbCommitBeforeAck_replaysBatchIdempotentlyAndAcksRedis() {
        when(redisTemplate.opsForValue()).thenReturn(valueOps);
        when(redisTemplate.opsForHash()).thenReturn(hashOps);
        when(transactionManager.getTransaction(any())).thenReturn(txStatus);
        when(valueOps.setIfAbsent(eq("zhiyuan:lock:progress:flush"), anyString(), any(Duration.class))).thenReturn(true);
        // Frozen row survived crash after DB commit before ack_progress.lua executed
        when(hashOps.values("progress:v2:processing")).thenReturn(List.of(
                """
                {"token":"22222222-2222-2222-2222-222222222222","userId":1001,"courseId":1,"lessonId":103,"readPercent":70,"latestReadPercent":70,"activeHeading":"延迟队列","staySeconds":30,"updatedAt":"2026-12-16T08:05:00Z","eventTimeMs":1765872300000}
                """));
        // DB CTE `ON CONFLICT DO NOTHING` returns 0 updated rows because token was already committed before crash
        when(jdbcTemplate.batchUpdate(anyString(), any(BatchPreparedStatementSetter.class))).thenReturn(new int[]{0});

        int flushed = service.flushDirtyProgressToDatabase();

        assertEquals(0, flushed);
        // Must still ACK and remove the already-committed token from processing hash
        verify(redisTemplate).execute(
                any(RedisScript.class),
                eq(List.of("progress:v2:processing")),
                eq("1001:103"),
                eq("22222222-2222-2222-2222-222222222222")
        );
    }

    @Test
    void restartBeforeDbCommit_reclaimsProcessingBeforePromotingPending() {
        when(redisTemplate.opsForValue()).thenReturn(valueOps);
        when(redisTemplate.opsForHash()).thenReturn(hashOps);
        when(transactionManager.getTransaction(any())).thenReturn(txStatus);
        when(valueOps.setIfAbsent(eq("zhiyuan:lock:progress:flush"), anyString(), any(Duration.class))).thenReturn(true);
        // First pass drains orphaned processing hash from crashed worker; second pass promotes new pending hash
        when(redisTemplate.hasKey("progress:v2:pending")).thenReturn(true);
        when(redisTemplate.renameIfAbsent("progress:v2:pending", "progress:v2:processing")).thenReturn(true);
        when(hashOps.values("progress:v2:processing"))
                .thenReturn(List.of("""
                        {"token":"33333333-3333-3333-3333-333333333333","userId":1001,"courseId":1,"lessonId":101,"readPercent":40,"latestReadPercent":40,"activeHeading":"A","staySeconds":15,"updatedAt":"2026-12-16T08:00:00Z"}
                        """))
                .thenReturn(List.of("""
                        {"token":"44444444-4444-4444-4444-444444444444","userId":1001,"courseId":1,"lessonId":102,"readPercent":60,"latestReadPercent":60,"activeHeading":"B","staySeconds":20,"updatedAt":"2026-12-16T08:01:00Z"}
                        """));
        when(jdbcTemplate.batchUpdate(anyString(), any(BatchPreparedStatementSetter.class))).thenReturn(new int[]{1});

        int flushed = service.flushDirtyProgressToDatabase();

        assertEquals(2, flushed);
        verify(redisTemplate).renameIfAbsent("progress:v2:pending", "progress:v2:processing");
        verify(valueOps).increment("zhiyuan:metrics:heartbeat:v2:db_flushes", 2);
        verify(valueOps).increment("zhiyuan:metrics:heartbeat:v2:sql_calls", 2);
        verify(valueOps).increment("zhiyuan:metrics:heartbeat:v2:db_transactions", 2);
    }

    @Test
    void outOfOrderEventTime_forwardsTimestampToHeartbeatLua() {
        when(redisTemplate.execute(any(RedisScript.class), anyList(), any(Object[].class))).thenReturn(1L);

        long olderEventMs = 1765872000000L;
        Map<String, Object> res = service.recordHeartbeat(1001L, 2L, 202L, 45, "旧章节", 15, olderEventMs);

        assertEquals(olderEventMs, res.get("eventTimeMs"));
        verify(redisTemplate).execute(
                any(RedisScript.class),
                eq(List.of("progress:user:1001", "progress:user:1001:lesson:202", "progress:v2:pending", "zhiyuan:metrics:heartbeat:v2:total")),
                eq("1001"), eq("2"), eq("202"), eq("45"), eq("旧章节"), eq("15"),
                anyString(), anyString(), eq("live"), eq(Long.toString(olderEventMs))
        );
    }

    @Test
    void coalescingStats_reportsIncompleteWhenZeroFlushesWithPendingData() {
        when(redisTemplate.opsForValue()).thenReturn(valueOps);
        when(redisTemplate.opsForHash()).thenReturn(hashOps);
        when(valueOps.get("zhiyuan:metrics:heartbeat:v2:total")).thenReturn("300");
        when(valueOps.get("zhiyuan:metrics:heartbeat:v2:db_flushes")).thenReturn("0");
        when(valueOps.get("zhiyuan:metrics:heartbeat:v2:sql_calls")).thenReturn("0");
        when(valueOps.get("zhiyuan:metrics:heartbeat:v2:db_transactions")).thenReturn("0");
        when(hashOps.size("progress:v2:pending")).thenReturn(10L);
        when(hashOps.size("progress:v2:processing")).thenReturn(0L);

        Map<String, Object> stats = service.getCoalescingStats();

        assertEquals("INCOMPLETE", stats.get("status"));
        assertNull(stats.get("writeReductionPercent"));
        assertEquals(300L, stats.get("totalHeartbeatsAbsorbed"));
        assertEquals(0L, stats.get("totalDbFlushes"));
        assertEquals(10L, stats.get("pendingDirtyEntries"));
    }
}
