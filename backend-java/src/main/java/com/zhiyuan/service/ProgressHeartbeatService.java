package com.zhiyuan.service;

import com.zhiyuan.entity.UserLessonProgress;
import com.zhiyuan.entity.UserLessonProgressId;
import com.zhiyuan.repository.UserLessonProgressRepository;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.core.io.ClassPathResource;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.springframework.data.redis.RedisConnectionFailureException;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.dao.DataIntegrityViolationException;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.data.redis.core.script.DefaultRedisScript;
import org.springframework.jdbc.core.BatchPreparedStatementSetter;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.TransactionDefinition;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.transaction.support.TransactionTemplate;

import java.sql.PreparedStatement;
import java.sql.SQLException;
import java.time.Duration;
import java.time.Instant;
import java.time.OffsetDateTime;
import java.time.ZoneOffset;
import java.util.*;
import java.util.concurrent.*;

@Service
public class ProgressHeartbeatService {
    private static final Logger log = LoggerFactory.getLogger(ProgressHeartbeatService.class);
    private static final String USER_SNAPSHOT_PREFIX = "progress:user:";
    private static final String BUFFER = "progress:v2:";
    private static final ObjectMapper MAPPER = new ObjectMapper();
    private static final DefaultRedisScript<Long> HEARTBEAT = script("heartbeat");
    private static final DefaultRedisScript<Long> ACK = script("ack_progress");

    private static DefaultRedisScript<Long> script(String name) {
        DefaultRedisScript<Long> result = new DefaultRedisScript<>();
        result.setLocation(new ClassPathResource("lua/" + name + ".lua"));
        result.setResultType(Long.class);
        return result;
    }

    @Value("${zhiyuan.progress.direct:false}")
    private boolean direct;

    private static final String FLUSH_LOCK_KEY = "zhiyuan:lock:progress:flush";
    private static final String METRIC_HEARTBEATS_KEY = "zhiyuan:metrics:heartbeat:v2:total";
    private static final String METRIC_DB_FLUSHES_KEY = "zhiyuan:metrics:heartbeat:v2:db_flushes";
    private static final String METRIC_SQL_CALLS_KEY = "zhiyuan:metrics:heartbeat:v2:sql_calls";
    private static final String METRIC_DB_TX_KEY = "zhiyuan:metrics:heartbeat:v2:db_transactions";
    private static final int BATCH_SIZE = 500;
    private static final long LOCK_TTL_MS = 25_000L;
    private static final long LOCK_RENEW_INTERVAL_MS = 8_000L;

    private static final String NATIVE_BATCH_UPSERT_SQL = """
            WITH accepted AS (
                INSERT INTO progress_receipts(token) VALUES (?)
                ON CONFLICT DO NOTHING RETURNING token
            )
            INSERT INTO user_lesson_progress AS p
                (user_id, course_id, lesson_id, read_percent, latest_read_percent, active_heading, stay_seconds, is_completed, last_read_at)
            SELECT ?, ?, ?, ?, ?, ?, ?, ?, ? FROM accepted
            ON CONFLICT (user_id, lesson_id) DO UPDATE SET
                read_percent = GREATEST(p.read_percent, EXCLUDED.read_percent),
                latest_read_percent = CASE WHEN EXCLUDED.last_read_at >= p.last_read_at
                    THEN EXCLUDED.latest_read_percent ELSE p.latest_read_percent END,
                active_heading = CASE WHEN EXCLUDED.last_read_at >= p.last_read_at
                    AND EXCLUDED.active_heading <> '' THEN EXCLUDED.active_heading ELSE p.active_heading END,
                stay_seconds = p.stay_seconds + EXCLUDED.stay_seconds,
                is_completed = p.is_completed OR EXCLUDED.is_completed,
                last_read_at = GREATEST(p.last_read_at, EXCLUDED.last_read_at)
            """;

    private final StringRedisTemplate redisTemplate;
    private final UserLessonProgressRepository progressRepository;
    private final JdbcTemplate jdbcTemplate;
    private final TransactionTemplate batchTransactionTemplate;
    private final DefaultRedisScript<Long> unlockScript;
    private final DefaultRedisScript<Long> renewLockScript;
    private final ScheduledExecutorService lockWatchdogExecutor =
            Executors.newSingleThreadScheduledExecutor(r -> {
                Thread t = new Thread(r, "progress-lock-watchdog");
                t.setDaemon(true);
                return t;
            });

    public ProgressHeartbeatService(
            StringRedisTemplate redisTemplate,
            UserLessonProgressRepository progressRepository,
            JdbcTemplate jdbcTemplate,
            PlatformTransactionManager transactionManager
    ) {
        this.redisTemplate = redisTemplate;
        this.progressRepository = progressRepository;
        this.jdbcTemplate = jdbcTemplate;
        this.batchTransactionTemplate = new TransactionTemplate(transactionManager);
        this.batchTransactionTemplate.setPropagationBehavior(TransactionDefinition.PROPAGATION_REQUIRES_NEW);
        this.unlockScript = new DefaultRedisScript<>();
        this.unlockScript.setLocation(new ClassPathResource("lua/unlock.lua"));
        this.unlockScript.setResultType(Long.class);
        this.renewLockScript = new DefaultRedisScript<>();
        this.renewLockScript.setLocation(new ClassPathResource("lua/renew_lock.lua"));
        this.renewLockScript.setResultType(Long.class);
    }

    public Map<String, Object> recordHeartbeat(
            Long userId,
            Long courseId,
            Long lessonId,
            Integer readPercent,
            String activeHeading,
            Integer deltaSeconds
    ) {
        return recordHeartbeat(userId, courseId, lessonId, readPercent, activeHeading, deltaSeconds, null);
    }

    public Map<String, Object> recordHeartbeat(
            Long userId,
            Long courseId,
            Long lessonId,
            Integer readPercent,
            String activeHeading,
            Integer deltaSeconds,
            Long eventTimeMs
    ) {
        int safePercent = Math.max(0, Math.min(100, readPercent != null ? readPercent : 0));
        String safeHeading = activeHeading != null ? activeHeading : "";
        int safeDelta = Math.max(0, deltaSeconds != null ? deltaSeconds : 15);
        long safeEventTimeMs = eventTimeMs != null && eventTimeMs > 0 ? eventTimeMs : System.currentTimeMillis();
        OffsetDateTime eventTime = OffsetDateTime.ofInstant(Instant.ofEpochMilli(safeEventTimeMs), ZoneOffset.UTC);
        String eventIso = eventTime.toString();

        try {
            if (direct) {
                upsertProgressDirect(userId, courseId, lessonId, safePercent, safeHeading, safeDelta, eventTime);
            } else {
                enqueue(BUFFER, userId, courseId, lessonId, safePercent, safeHeading, safeDelta, eventIso, safeEventTimeMs);
            }
        } catch (RedisConnectionFailureException ex) {
            log.warn("Redis unavailable, writing progress directly");
            upsertProgressDirect(userId, courseId, lessonId, safePercent, safeHeading, safeDelta, eventTime);
        }

        return Map.of(
                "ok", true,
                "courseId", courseId,
                "lessonId", lessonId,
                "readPercent", safePercent,
                "latestReadPercent", safePercent,
                "activeHeading", safeHeading,
                "updatedAt", eventIso,
                "eventTimeMs", safeEventTimeMs
        );
    }

    private void enqueue(String buffer, long user, long course, long lesson, int percent,
                         String heading, int seconds, String timestamp, long eventTimeMs) {
        String key = USER_SNAPSHOT_PREFIX + user;
        Long stored = redisTemplate.execute(HEARTBEAT,
                List.of(key, key + ":lesson:" + lesson, buffer + "pending", METRIC_HEARTBEATS_KEY),
                Long.toString(user), Long.toString(course), Long.toString(lesson), Integer.toString(percent),
                heading, Integer.toString(seconds), timestamp, UUID.randomUUID().toString(),
                BUFFER.equals(buffer) ? "live" : "benchmark", Long.toString(eventTimeMs));
        if (!Long.valueOf(1).equals(stored)) throw new IllegalStateException("Heartbeat not accepted");
    }

    @Scheduled(fixedDelayString = "${zhiyuan.progress.flush-ms:30000}")
    public int flushDirtyProgressToDatabase() {
        String lockToken = UUID.randomUUID().toString();
        Boolean acquired;
        try {
            acquired = redisTemplate.opsForValue().setIfAbsent(FLUSH_LOCK_KEY, lockToken, Duration.ofSeconds(25));
        } catch (Exception e) {
            return 0;
        }
        if (!Boolean.TRUE.equals(acquired)) {
            return 0;
        }

        ScheduledFuture<?> watchdogTask = lockWatchdogExecutor.scheduleAtFixedRate(() -> {
            try {
                Long renewed = redisTemplate.execute(
                        renewLockScript,
                        List.of(FLUSH_LOCK_KEY),
                        lockToken,
                        String.valueOf(LOCK_TTL_MS)
                );
                if (renewed == null || renewed == 0L) {
                    log.debug("Progress flush lock watchdog noticed lock no longer owned (lock={})", lockToken.substring(0, 8));
                }
            } catch (Exception ex) {
                log.warn("Progress flush lock renewal failed: {}", ex.getMessage());
            }
        }, LOCK_RENEW_INTERVAL_MS, LOCK_RENEW_INTERVAL_MS, TimeUnit.MILLISECONDS);
        try {
            DrainMetrics metrics = drainWithMetrics(BUFFER, null);
            if (metrics.rowsApplied > 0) {
                redisTemplate.opsForValue().increment(METRIC_DB_FLUSHES_KEY, metrics.rowsApplied);
            }
            if (metrics.sqlCalls > 0) {
                redisTemplate.opsForValue().increment(METRIC_SQL_CALLS_KEY, metrics.sqlCalls);
            }
            if (metrics.transactions > 0) {
                redisTemplate.opsForValue().increment(METRIC_DB_TX_KEY, metrics.transactions);
            }
            return metrics.rowsApplied;
        } finally {
            watchdogTask.cancel(false);
            try {
                redisTemplate.execute(unlockScript, List.of(FLUSH_LOCK_KEY), lockToken);
            } catch (Exception ignored) {
            }
        }
    }

    private static final class DrainMetrics {
        int rowsApplied = 0;
        int sqlCalls = 0;
        int transactions = 0;
    }

    // A fixed in-flight hash survives restarts. A new hash is promoted only after its predecessor is drained.
    private DrainMetrics drainWithMetrics(String buffer, List<UUID> appliedTokensOut) {
        DrainMetrics metrics = new DrainMetrics();
        String frozen = buffer + "processing";
        persistFrozen(frozen, metrics, appliedTokensOut);
        if (Boolean.TRUE.equals(redisTemplate.hasKey(buffer + "pending"))
                && Boolean.TRUE.equals(redisTemplate.renameIfAbsent(buffer + "pending", frozen))) {
            persistFrozen(frozen, metrics, appliedTokensOut);
        }
        return metrics;
    }

    private void persistFrozen(String frozen, DrainMetrics metrics, List<UUID> appliedTokensOut) {
        List<ProgressRow> batch = new ArrayList<>(BATCH_SIZE);
        for (Object json : redisTemplate.opsForHash().values(frozen)) {
            try {
                batch.add(MAPPER.readValue(json.toString(), ProgressRow.class));
            } catch (java.io.IOException ex) {
                throw new IllegalStateException("Invalid frozen heartbeat", ex);
            }
            if (batch.size() == BATCH_SIZE) {
                persistBatch(frozen, batch, metrics, appliedTokensOut);
                batch.clear();
            }
        }
        persistBatch(frozen, batch, metrics, appliedTokensOut);
    }

    private void persistBatch(String frozen, List<ProgressRow> batch, DrainMetrics metrics, List<UUID> appliedTokensOut) {
        if (batch.isEmpty()) return;
        int applied;
        try {
            metrics.transactions++;
            metrics.sqlCalls++;
            applied = Objects.requireNonNull(batchTransactionTemplate.execute(status -> {
                int[] updates = jdbcTemplate.batchUpdate(NATIVE_BATCH_UPSERT_SQL, new BatchPreparedStatementSetter() {
                    public void setValues(PreparedStatement ps, int i) throws SQLException {
                        ProgressRow row = batch.get(i);
                        int latestPct = row.latestReadPercent != null ? row.latestReadPercent : row.readPercent;
                        ps.setObject(1, row.token);
                        ps.setLong(2, row.userId);
                        ps.setLong(3, row.courseId);
                        ps.setLong(4, row.lessonId);
                        ps.setInt(5, row.readPercent);
                        ps.setInt(6, latestPct);
                        ps.setString(7, row.activeHeading != null ? row.activeHeading : "");
                        ps.setInt(8, row.staySeconds);
                        ps.setBoolean(9, row.readPercent >= 90);
                        ps.setObject(10, OffsetDateTime.parse(row.updatedAt));
                    }
                    public int getBatchSize() { return batch.size(); }
                });
                return (int) Arrays.stream(updates).filter(n -> n != 0).count();
            }));
            if (appliedTokensOut != null) {
                for (ProgressRow row : batch) {
                    appliedTokensOut.add(row.token);
                }
            }
        } catch (DataIntegrityViolationException ex) {
            if (batch.size() > 1) {
                for (ProgressRow row : batch) {
                    persistBatch(frozen, List.of(row), metrics, appliedTokensOut);
                }
                return;
            }
            ProgressRow row = batch.get(0);
            // Preserve rejected rows separately for inspection, without blocking valid traffic.
            redisTemplate.opsForHash().put(frozen + ":rejected", row.token.toString(),
                    MAPPER.valueToTree(row).toString());
            log.error("Quarantined invalid heartbeat {}", row.token, ex);
            applied = 0;
        }
        List<String> args = new ArrayList<>();
        for (ProgressRow row : batch) {
            args.add(row.userId + ":" + row.lessonId);
            args.add(row.token.toString());
        }
        redisTemplate.execute(ACK, List.of(frozen), args.toArray());
        metrics.rowsApplied += applied;
    }

    @com.fasterxml.jackson.annotation.JsonIgnoreProperties(ignoreUnknown = true)
    private record ProgressRow(UUID token, long userId, long courseId, long lessonId,
                               int readPercent, Integer latestReadPercent,
                               String activeHeading, int staySeconds, String updatedAt, Long eventTimeMs) {}

    public Map<String, Object> getCoalescingStats() {
        long totalHeartbeats = 0;
        long totalDbFlushes = 0;
        long totalSqlCalls = 0;
        long totalTransactions = 0;
        long pendingDirty = 0;
        try {
            String hb = redisTemplate.opsForValue().get(METRIC_HEARTBEATS_KEY);
            String fl = redisTemplate.opsForValue().get(METRIC_DB_FLUSHES_KEY);
            String sql = redisTemplate.opsForValue().get(METRIC_SQL_CALLS_KEY);
            String tx = redisTemplate.opsForValue().get(METRIC_DB_TX_KEY);
            long sz = redisTemplate.opsForHash().size(BUFFER + "pending") + redisTemplate.opsForHash().size(BUFFER + "processing");
            totalHeartbeats = hb != null ? Long.parseLong(hb) : 0;
            totalDbFlushes = fl != null ? Long.parseLong(fl) : 0;
            totalSqlCalls = sql != null ? Long.parseLong(sql) : 0;
            totalTransactions = tx != null ? Long.parseLong(tx) : 0;
            pendingDirty = sz;
        } catch (Exception ignored) {
        }
        double reductionPct = totalHeartbeats > 0
                ? Math.max(0.0, (1.0 - ((double) (totalDbFlushes + pendingDirty) / totalHeartbeats)) * 100.0)
                : 0.0;

        String status;
        if (totalHeartbeats == 0 && pendingDirty == 0) {
            status = "IDLE";
        } else if (totalDbFlushes == 0 && pendingDirty > 0) {
            status = "INCOMPLETE";
        } else if (pendingDirty > 0) {
            status = "PENDING_DRAIN";
        } else {
            status = "READY";
        }

        Map<String, Object> res = new LinkedHashMap<>();
        res.put("status", status);
        res.put("totalHeartbeatsAbsorbed", totalHeartbeats);
        res.put("totalDbFlushes", totalDbFlushes);
        res.put("totalSqlBatchCalls", totalSqlCalls);
        res.put("totalDbTransactions", totalTransactions);
        res.put("pendingDirtyEntries", pendingDirty);
        res.put("writeReductionPercent", "READY".equals(status) && totalDbFlushes > 0 ? Math.round(reductionPct * 100.0) / 100.0 : null);
        return res;
    }

    // Service-level measurement only. Independent buffers and synthetic IDs exclude other requests.
    public Map<String, Object> runCoalescingBenchmark(int totalRequests, int simulatedUsers) {
        int requests = Math.max(20, Math.min(2000, totalRequests));
        int users = Math.min(requests, Math.max(1, Math.min(50, simulatedUsers)));
        String buffer = "progress:benchmark:" + UUID.randomUUID() + ":";
        long base = ThreadLocalRandom.current().nextLong(-9000000000000000L, -1000000000L);
        ExecutorService pool = Executors.newFixedThreadPool(Math.min(32, requests));
        List<Callable<Long>> tasks = new ArrayList<>();
        for (int i = 0; i < requests; i++) {
            long uid = base + i % users;
            tasks.add(() -> {
                long start = System.nanoTime();
                long nowMs = System.currentTimeMillis();
                enqueue(buffer, uid, 1, 101, 50, "benchmark", 1,
                        OffsetDateTime.ofInstant(Instant.ofEpochMilli(nowMs), ZoneOffset.UTC).toString(), nowMs);
                return System.nanoTime() - start;
            });
        }
        long start = System.nanoTime();
        List<Long> times = new ArrayList<>();
        List<UUID> appliedTokens = new ArrayList<>();
        try {
            for (Future<Long> result : pool.invokeAll(tasks, 30, TimeUnit.SECONDS)) {
                try { times.add(result.get()); }
                catch (ExecutionException | CancellationException ex) { log.warn("Benchmark request failed", ex); }
            }
            long drainStart = System.nanoTime();
            DrainMetrics drainMetrics = drainWithMetrics(buffer, appliedTokens);
            long drainElapsedMs = TimeUnit.NANOSECONDS.toMillis(System.nanoTime() - drainStart);
            int rows = drainMetrics.rowsApplied;
            long elapsed = Math.max(1, TimeUnit.NANOSECONDS.toMillis(System.nanoTime() - start));
            Long seconds = jdbcTemplate.queryForObject("""
                    SELECT COALESCE(sum(stay_seconds),0) FROM user_lesson_progress
                    WHERE user_id >= ? AND user_id < ? AND lesson_id=101
                    """, Long.class, base, base + users);
            long verifiedSeconds = seconds != null ? seconds : 0L;
            long driftSeconds = Math.abs(verifiedSeconds - times.size());
            boolean complete = times.size() == requests && rows == users && driftSeconds == 0;
            Collections.sort(times);
            Map<String,Object> report = new LinkedHashMap<>();
            report.put("scope", "service");
            report.put("status", complete ? "COMPLETED" : "INCOMPLETE");
            report.put("complete", complete);
            report.put("totalRequests", requests);
            report.put("successfulRequests", times.size());
            report.put("errorRate", requests > 0 ? Math.round((1.0 - times.size() / (double) requests) * 10000) / 100.0 : 0.0);
            report.put("simulatedUsers", users);
            report.put("uniqueUserLessonPairs", users);
            report.put("dbRowsFlushed", rows);
            report.put("sqlBatchCalls", drainMetrics.sqlCalls);
            report.put("dbTransactions", drainMetrics.transactions);
            report.put("drainElapsedMs", drainElapsedMs);
            report.put("verifiedSeconds", verifiedSeconds);
            report.put("durationDriftSeconds", driftSeconds);
            report.put("writeReductionPercent", complete ? Math.round((1.0 - rows / (double) requests) * 10000) / 100.0 : null);
            report.put("totalElapsedMs", elapsed);
            report.put("qps", complete ? Math.round(times.size() * 1000.0 / elapsed) : null);
            report.put("avgLatencyMs", Math.round((times.stream().mapToLong(Long::longValue).average().orElse(0) / 1e6) * 100.0) / 100.0);
            report.put("p95LatencyMs", percentile(times, 0.95));
            report.put("p99LatencyMs", percentile(times, 0.99));
            report.put("overallStats", getCoalescingStats());
            return report;
        } catch (InterruptedException ex) {
            Thread.currentThread().interrupt();
            throw new IllegalStateException("Benchmark interrupted", ex);
        } finally {
            pool.shutdownNow();
            for (String suffix : List.of("pending", "processing", "processing:rejected")) {
                redisTemplate.expire(buffer + suffix, Duration.ofMinutes(10));
            }
            jdbcTemplate.update("DELETE FROM user_lesson_progress WHERE user_id >= ? AND user_id < ? AND lesson_id=101",
                    base, base + users);
            if (!appliedTokens.isEmpty()) {
                try {
                    jdbcTemplate.batchUpdate("DELETE FROM progress_receipts WHERE token = ?", new BatchPreparedStatementSetter() {
                        public void setValues(PreparedStatement ps, int i) throws SQLException {
                            ps.setObject(1, appliedTokens.get(i));
                        }
                        public int getBatchSize() { return appliedTokens.size(); }
                    });
                } catch (Exception ignored) {
                }
            }
        }
    }

    private static double percentile(List<Long> times, double p) {
        return times.isEmpty() ? 0 : Math.round(times.get((int) Math.ceil(times.size() * p) - 1) / 1e4) / 100.0;
    }

    @Transactional
    public Map<String, Object> markCompleted(Long userId, Long courseId, Long lessonId, boolean completed) {
        UserLessonProgress entity = progressRepository.findById(new UserLessonProgressId(userId, lessonId))
                .orElseGet(() -> {
                    UserLessonProgress p = new UserLessonProgress();
                    p.setUserId(userId);
                    p.setCourseId(courseId);
                    p.setLessonId(lessonId);
                    return p;
                });
        entity.setCourseId(courseId);
        entity.setIsCompleted(completed);
        if (completed) {
            entity.setReadPercent(100);
            entity.setLatestReadPercent(100);
        }
        entity.setLastReadAt(OffsetDateTime.now());
        progressRepository.save(entity);
        return Map.of(
                "userId", userId,
                "courseId", courseId,
                "lessonId", lessonId,
                "isCompleted", completed,
                "readPercent", entity.getReadPercent()
        );
    }

    public Map<String, Object> getCurrentSnapshot(Long userId) {
        try {
            Map<Object, Object> hash = redisTemplate.opsForHash().entries(USER_SNAPSHOT_PREFIX + userId);
            if (!hash.isEmpty() && hash.containsKey("lesson_id")) {
                int readPct = Integer.parseInt(String.valueOf(hash.getOrDefault("read_percent", "0")));
                int latestPct = Integer.parseInt(String.valueOf(hash.getOrDefault("latest_read_percent", String.valueOf(readPct))));
                return Map.of(
                        "source", "redis",
                        "courseId", Long.valueOf(String.valueOf(hash.get("course_id"))),
                        "lessonId", Long.valueOf(String.valueOf(hash.get("lesson_id"))),
                        "readPercent", readPct,
                        "latestReadPercent", latestPct,
                        "activeHeading", String.valueOf(hash.getOrDefault("active_heading", ""))
                );
            }
        } catch (Exception e) {
            log.warn("Redis read failed for current snapshot userId={}", userId);
        }

        return progressRepository.findTopByUserIdOrderByLastReadAtDesc(userId)
                .map(p -> Map.<String, Object>of(
                        "source", "postgres",
                        "courseId", p.getCourseId(),
                        "lessonId", p.getLessonId(),
                        "readPercent", p.getReadPercent(),
                        "latestReadPercent", p.getLatestReadPercent() != null ? p.getLatestReadPercent() : p.getReadPercent(),
                        "activeHeading", p.getActiveHeading()
                ))
                .orElse(Collections.emptyMap());
    }

    private void upsertProgressDirect(
            Long userId, Long courseId, Long lessonId,
            int readPercent, String activeHeading, int deltaSeconds, OffsetDateTime eventTime
    ) {
        jdbcTemplate.update(
                """
                INSERT INTO user_lesson_progress
                    (user_id, course_id, lesson_id, read_percent, latest_read_percent, active_heading, stay_seconds, is_completed, last_read_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (user_id, lesson_id) DO UPDATE SET
                    course_id           = EXCLUDED.course_id,
                    read_percent        = GREATEST(user_lesson_progress.read_percent, EXCLUDED.read_percent),
                    latest_read_percent = CASE WHEN EXCLUDED.last_read_at >= user_lesson_progress.last_read_at
                        THEN EXCLUDED.latest_read_percent ELSE user_lesson_progress.latest_read_percent END,
                    active_heading      = CASE WHEN EXCLUDED.last_read_at >= user_lesson_progress.last_read_at
                        AND EXCLUDED.active_heading <> '' THEN EXCLUDED.active_heading ELSE user_lesson_progress.active_heading END,
                    stay_seconds        = user_lesson_progress.stay_seconds + ?,
                    is_completed        = user_lesson_progress.is_completed OR EXCLUDED.is_completed,
                    last_read_at        = GREATEST(user_lesson_progress.last_read_at, EXCLUDED.last_read_at)
                """,
                userId, courseId, lessonId, readPercent, readPercent, activeHeading, deltaSeconds, readPercent >= 90, eventTime, deltaSeconds
        );
    }
}
