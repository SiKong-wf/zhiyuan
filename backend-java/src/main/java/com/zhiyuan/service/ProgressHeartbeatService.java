package com.zhiyuan.service;

import com.zhiyuan.entity.UserLessonProgress;
import com.zhiyuan.entity.UserLessonProgressId;
import com.zhiyuan.repository.UserLessonProgressRepository;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.core.io.ClassPathResource;
import org.springframework.dao.DataAccessResourceFailureException;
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
import java.time.OffsetDateTime;
import java.util.*;
import java.util.concurrent.*;

@Service
public class ProgressHeartbeatService {
    private static final Logger log = LoggerFactory.getLogger(ProgressHeartbeatService.class);
    private static final String USER_SNAPSHOT_PREFIX = "progress:user:";
    private static final String DIRTY_SET_KEY = "progress:dirty_entries";
    private static final String FLUSHING_SET_PREFIX = "progress:dirty_flushing:";
    private static final String FLUSH_LOCK_KEY = "zhiyuan:lock:progress:flush";
    private static final String METRIC_HEARTBEATS_KEY = "zhiyuan:metrics:heartbeat:total";
    private static final String METRIC_DB_FLUSHES_KEY = "zhiyuan:metrics:heartbeat:db_flushes";
    private static final int BATCH_SIZE = 500;

    private static final String NATIVE_BATCH_UPSERT_SQL = """
            INSERT INTO user_lesson_progress
                (user_id, course_id, lesson_id, read_percent, active_heading, stay_seconds, is_completed, last_read_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, NOW())
            ON CONFLICT (user_id, lesson_id) DO UPDATE SET
                course_id      = EXCLUDED.course_id,
                read_percent   = GREATEST(user_lesson_progress.read_percent, EXCLUDED.read_percent),
                active_heading = CASE
                                     WHEN EXCLUDED.active_heading <> '' THEN EXCLUDED.active_heading
                                     ELSE user_lesson_progress.active_heading
                                 END,
                stay_seconds   = GREATEST(user_lesson_progress.stay_seconds, EXCLUDED.stay_seconds),
                is_completed   = user_lesson_progress.is_completed OR EXCLUDED.is_completed,
                last_read_at   = NOW()
            """;

    private final StringRedisTemplate redisTemplate;
    private final UserLessonProgressRepository progressRepository;
    private final JdbcTemplate jdbcTemplate;
    private final TransactionTemplate batchTransactionTemplate;
    private final DefaultRedisScript<Long> unlockScript;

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
    }

    public Map<String, Object> recordHeartbeat(
            Long userId,
            Long courseId,
            Long lessonId,
            Integer readPercent,
            String activeHeading,
            Integer deltaSeconds
    ) {
        int safePercent = Math.max(0, Math.min(100, readPercent != null ? readPercent : 0));
        String safeHeading = activeHeading != null ? activeHeading : "";
        int safeDelta = Math.max(0, deltaSeconds != null ? deltaSeconds : 15);
        String nowIso = OffsetDateTime.now().toString();

        String userKey = USER_SNAPSHOT_PREFIX + userId;
        String lessonKey = USER_SNAPSHOT_PREFIX + userId + ":lesson:" + lessonId;

        try {
            Map<String, String> snapshot = new HashMap<>();
            snapshot.put("course_id", String.valueOf(courseId));
            snapshot.put("lesson_id", String.valueOf(lessonId));
            snapshot.put("read_percent", String.valueOf(safePercent));
            snapshot.put("active_heading", safeHeading);
            snapshot.put("updated_at", nowIso);

            redisTemplate.opsForHash().putAll(userKey, snapshot);
            redisTemplate.expire(userKey, Duration.ofDays(7));

            redisTemplate.opsForHash().putAll(lessonKey, snapshot);
            redisTemplate.opsForHash().increment(lessonKey, "stay_seconds", safeDelta);
            redisTemplate.expire(lessonKey, Duration.ofDays(7));

            redisTemplate.opsForSet().add(DIRTY_SET_KEY, userId + ":" + lessonId);
            redisTemplate.opsForValue().increment(METRIC_HEARTBEATS_KEY);
        } catch (Exception e) {
            log.warn("Redis heartbeat write failed, falling back to direct DB upsert: {}", e.getMessage());
            upsertProgressDirect(userId, courseId, lessonId, safePercent, safeHeading, safeDelta);
        }

        return Map.of(
                "ok", true,
                "courseId", courseId,
                "lessonId", lessonId,
                "readPercent", safePercent,
                "activeHeading", safeHeading,
                "updatedAt", nowIso
        );
    }

    /**
     * Enterprise dual-buffer RENAME + per-batch PostgreSQL native UPSERT protected by distributed lock + unlock.lua.
     * Each batch (up to BATCH_SIZE) runs in its own isolated transaction:
     * - Prevents holding a DB connection during Redis lock/read phases and works even on self-invocation (benchmark).
     * - Failed batches restore only their own entries back to the dirty set without rolling back succeeded batches.
     * - DataIntegrityViolationException falls back to row-by-row isolation so one poison-pill row cannot block 499 valid rows.
     */
    @Scheduled(fixedDelay = 30000)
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

        String flushingKey = FLUSHING_SET_PREFIX + lockToken.substring(0, 8);
        int flushed = 0;
        int discardedPoisonRows = 0;
        Set<String> failedEntries = new LinkedHashSet<>();
        boolean batchesStarted = false;
        try {
            if (!Boolean.TRUE.equals(redisTemplate.hasKey(DIRTY_SET_KEY))) {
                return 0;
            }
            try {
                // Atomic dual-buffer swap: new concurrent heartbeats seamlessly create a fresh DIRTY_SET_KEY
                redisTemplate.rename(DIRTY_SET_KEY, flushingKey);
            } catch (Exception e) {
                return 0;
            }

            Set<String> dirtyEntries = redisTemplate.opsForSet().members(flushingKey);
            if (dirtyEntries == null || dirtyEntries.isEmpty()) {
                redisTemplate.delete(flushingKey);
                return 0;
            }

            List<ProgressRow> rowsToUpsert = new ArrayList<>(dirtyEntries.size());
            for (String entry : dirtyEntries) {
                String[] parts = entry.split(":");
                if (parts.length != 2) continue;
                try {
                    long userId = Long.parseLong(parts[0]);
                    long lessonId = Long.parseLong(parts[1]);
                    String lessonKey = USER_SNAPSHOT_PREFIX + userId + ":lesson:" + lessonId;
                    Map<Object, Object> hash = redisTemplate.opsForHash().entries(lessonKey);
                    if (hash.isEmpty() || hash.get("course_id") == null) {
                        continue;
                    }
                    long courseId = Long.parseLong(String.valueOf(hash.get("course_id")));
                    int readPercent = Integer.parseInt(String.valueOf(hash.getOrDefault("read_percent", "0")));
                    String activeHeading = String.valueOf(hash.getOrDefault("active_heading", ""));
                    int staySeconds = Integer.parseInt(String.valueOf(hash.getOrDefault("stay_seconds", "0")));
                    boolean completed = readPercent >= 90;
                    rowsToUpsert.add(new ProgressRow(userId, courseId, lessonId, readPercent, activeHeading, staySeconds, completed));
                } catch (Exception e) {
                    log.warn("Skipped malformed progress entry {}: {}", entry, e.getMessage());
                }
            }

            batchesStarted = true;
            for (int start = 0; start < rowsToUpsert.size(); start += BATCH_SIZE) {
                int end = Math.min(start + BATCH_SIZE, rowsToUpsert.size());
                List<ProgressRow> batch = rowsToUpsert.subList(start, end);
                try {
                    batchTransactionTemplate.executeWithoutResult(status -> executeNativeBatchUpsert(batch));
                    flushed += batch.size();
                    removeEntriesFromTempSet(flushingKey, batch);
                } catch (DataIntegrityViolationException dive) {
                    // Batch rolled back; isolate poison-pill rows individually so valid rows in the same batch still persist
                    log.warn("Batch [{}-{}) hit data integrity error, isolating row-by-row: {}", start, end, dive.getMessage());
                    IsolationOutcome outcome = isolateBatchRowByRow(batch, flushingKey, failedEntries);
                    flushed += outcome.flushed();
                    discardedPoisonRows += outcome.discarded();
                    if (outcome.dbUnavailable()) {
                        addEntriesToFailed(rowsToUpsert.subList(end, rowsToUpsert.size()), failedEntries);
                        break;
                    }
                } catch (DataAccessResourceFailureException darfe) {
                    // Database connection unavailable: fail fast and restore current + remaining batches for next cycle
                    log.error("Database unavailable at batch [{}-{}), deferring remaining {} rows: {}",
                            start, end, rowsToUpsert.size() - start, darfe.getMessage());
                    addEntriesToFailed(rowsToUpsert.subList(start, rowsToUpsert.size()), failedEntries);
                    break;
                } catch (Exception batchEx) {
                    // Transient error on this batch only: roll back this batch, restore its entries, continue next batch
                    log.error("Batch [{}-{}) flush failed, restoring {} entries for retry: {}",
                            start, end, batch.size(), batchEx.getMessage());
                    addEntriesToFailed(batch, failedEntries);
                }
            }

            if (!failedEntries.isEmpty()) {
                redisTemplate.opsForSet().add(DIRTY_SET_KEY, failedEntries.toArray(new String[0]));
            }
            redisTemplate.delete(flushingKey);

            if (flushed > 0) {
                redisTemplate.opsForValue().increment(METRIC_DB_FLUSHES_KEY, flushed);
                log.info("Dual-buffer per-batch UPSERT finished: flushed={}, deferred={}, discardedPoison={} (lock={})",
                        flushed, failedEntries.size(), discardedPoisonRows, lockToken.substring(0, 8));
            } else if (!failedEntries.isEmpty() || discardedPoisonRows > 0) {
                log.warn("Dual-buffer per-batch UPSERT flushed 0 rows: deferred={}, discardedPoison={} (lock={})",
                        failedEntries.size(), discardedPoisonRows, lockToken.substring(0, 8));
            }
        } catch (Exception e) {
            log.error("Progress flush aborted unexpectedly, restoring entries to dirty set: {}", e.getMessage());
            try {
                if (!batchesStarted) {
                    Set<String> rollbackEntries = redisTemplate.opsForSet().members(flushingKey);
                    if (rollbackEntries != null && !rollbackEntries.isEmpty()) {
                        redisTemplate.opsForSet().add(DIRTY_SET_KEY, rollbackEntries.toArray(new String[0]));
                    }
                } else if (!failedEntries.isEmpty()) {
                    redisTemplate.opsForSet().add(DIRTY_SET_KEY, failedEntries.toArray(new String[0]));
                }
                redisTemplate.delete(flushingKey);
            } catch (Exception ignored) {
            }
            throw e;
        } finally {
            try {
                redisTemplate.execute(unlockScript, List.of(FLUSH_LOCK_KEY), lockToken);
            } catch (Exception ignored) {
            }
        }
        return flushed;
    }

    private IsolationOutcome isolateBatchRowByRow(
            List<ProgressRow> batch,
            String flushingKey,
            Set<String> failedEntries
    ) {
        int rowFlushed = 0;
        int discarded = 0;
        for (int i = 0; i < batch.size(); i++) {
            ProgressRow row = batch.get(i);
            try {
                batchTransactionTemplate.executeWithoutResult(status -> executeNativeBatchUpsert(List.of(row)));
                rowFlushed++;
                removeEntriesFromTempSet(flushingKey, List.of(row));
            } catch (DataIntegrityViolationException rowDive) {
                // Permanently invalid row (e.g. deleted user/course/lesson FK): drop to prevent infinite retry loop
                discarded++;
                removeEntriesFromTempSet(flushingKey, List.of(row));
                log.warn("Discarded poison-pill progress row {}: {}", row.entryKey(), rowDive.getMessage());
            } catch (DataAccessResourceFailureException darfe) {
                log.error("Database unavailable during row isolation at {}: {}", row.entryKey(), darfe.getMessage());
                addEntriesToFailed(batch.subList(i, batch.size()), failedEntries);
                return new IsolationOutcome(rowFlushed, discarded, true);
            } catch (Exception rowEx) {
                log.warn("Transient failure isolating progress row {}, deferring retry: {}", row.entryKey(), rowEx.getMessage());
                failedEntries.add(row.entryKey());
            }
        }
        return new IsolationOutcome(rowFlushed, discarded, false);
    }

    private void addEntriesToFailed(List<ProgressRow> rows, Set<String> failedEntries) {
        for (ProgressRow row : rows) {
            failedEntries.add(row.entryKey());
        }
    }

    private void removeEntriesFromTempSet(String flushingKey, List<ProgressRow> rows) {
        if (rows.isEmpty()) return;
        try {
            Object[] members = rows.stream().map(ProgressRow::entryKey).toArray();
            redisTemplate.opsForSet().remove(flushingKey, members);
        } catch (Exception ignored) {
        }
    }

    private record IsolationOutcome(int flushed, int discarded, boolean dbUnavailable) {}

    private void executeNativeBatchUpsert(List<ProgressRow> batch) {
        jdbcTemplate.batchUpdate(NATIVE_BATCH_UPSERT_SQL, new BatchPreparedStatementSetter() {
            @Override
            public void setValues(PreparedStatement ps, int i) throws SQLException {
                ProgressRow r = batch.get(i);
                ps.setLong(1, r.userId());
                ps.setLong(2, r.courseId());
                ps.setLong(3, r.lessonId());
                ps.setInt(4, r.readPercent());
                ps.setString(5, r.activeHeading());
                ps.setInt(6, r.staySeconds());
                ps.setBoolean(7, r.completed());
            }

            @Override
            public int getBatchSize() {
                return batch.size();
            }
        });
    }

    private record ProgressRow(
            long userId,
            long courseId,
            long lessonId,
            int readPercent,
            String activeHeading,
            int staySeconds,
            boolean completed
    ) {
        String entryKey() {
            return userId + ":" + lessonId;
        }
    }

    public Map<String, Object> getCoalescingStats() {
        long totalHeartbeats = 0;
        long totalDbFlushes = 0;
        long pendingDirty = 0;
        try {
            String hb = redisTemplate.opsForValue().get(METRIC_HEARTBEATS_KEY);
            String fl = redisTemplate.opsForValue().get(METRIC_DB_FLUSHES_KEY);
            Long sz = redisTemplate.opsForSet().size(DIRTY_SET_KEY);
            totalHeartbeats = hb != null ? Long.parseLong(hb) : 0;
            totalDbFlushes = fl != null ? Long.parseLong(fl) : 0;
            pendingDirty = sz != null ? sz : 0;
        } catch (Exception ignored) {
        }
        double reductionPct = totalHeartbeats > 0
                ? Math.max(0.0, (1.0 - ((double) (totalDbFlushes + pendingDirty) / totalHeartbeats)) * 100.0)
                : 0.0;

        Map<String, Object> res = new LinkedHashMap<>();
        res.put("totalHeartbeatsAbsorbed", totalHeartbeats);
        res.put("totalDbFlushes", totalDbFlushes);
        res.put("pendingDirtyEntries", pendingDirty);
        res.put("writeReductionPercent", Math.round(reductionPct * 100.0) / 100.0);
        return res;
    }

    /**
     * Built-in realistic burst benchmark: N concurrent heartbeat writes across M simulated users
     * coalesced via Redis Hash and flushed once via PostgreSQL native batch UPSERT.
     */
    public Map<String, Object> runCoalescingBenchmark(int totalRequests, int simulatedUsers) {
        int safeReq = Math.max(20, Math.min(2000, totalRequests));
        int safeUsers = Math.max(1, Math.min(50, simulatedUsers));
        ExecutorService pool = Executors.newFixedThreadPool(Math.min(32, safeReq));
        List<Long> latenciesNs = Collections.synchronizedList(new ArrayList<>(safeReq));

        long startNs = System.nanoTime();
        CountDownLatch latch = new CountDownLatch(safeReq);
        for (int i = 0; i < safeReq; i++) {
            final int idx = i;
            pool.submit(() -> {
                long t0 = System.nanoTime();
                try {
                    long simUid = 9000L + (idx % safeUsers);
                    int pct = Math.min(100, (idx * 7) % 101);
                    recordHeartbeat(simUid, 1L, 101L, pct, "压测模拟小节", 1);
                } finally {
                    latenciesNs.add(System.nanoTime() - t0);
                    latch.countDown();
                }
            });
        }
        try {
            latch.await(30, TimeUnit.SECONDS);
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
        } finally {
            pool.shutdown();
        }
        long totalElapsedMs = Math.max(1, (System.nanoTime() - startNs) / 1_000_000);
        int flushedRows = flushDirtyProgressToDatabase();

        Collections.sort(latenciesNs);
        double avgMs = latenciesNs.stream().mapToLong(Long::longValue).average().orElse(0) / 1_000_000.0;
        double p95Ms = latenciesNs.isEmpty() ? 0 : latenciesNs.get((int) (latenciesNs.size() * 0.95)) / 1_000_000.0;
        double p99Ms = latenciesNs.isEmpty() ? 0 : latenciesNs.get(Math.min(latenciesNs.size() - 1, (int) (latenciesNs.size() * 0.99))) / 1_000_000.0;
        double qps = (safeReq * 1000.0) / totalElapsedMs;
        double reductionPct = safeReq > 0 ? (1.0 - ((double) Math.max(1, flushedRows) / safeReq)) * 100.0 : 0.0;

        Map<String, Object> report = new LinkedHashMap<>();
        report.put("totalRequests", safeReq);
        report.put("simulatedUsers", safeUsers);
        report.put("dbRowsFlushed", flushedRows);
        report.put("writeReductionPercent", Math.round(reductionPct * 100.0) / 100.0);
        report.put("totalElapsedMs", totalElapsedMs);
        report.put("qps", Math.round(qps));
        report.put("avgLatencyMs", Math.round(avgMs * 100.0) / 100.0);
        report.put("p95LatencyMs", Math.round(p95Ms * 100.0) / 100.0);
        report.put("p99LatencyMs", Math.round(p99Ms * 100.0) / 100.0);
        report.put("overallStats", getCoalescingStats());
        return report;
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
                return Map.of(
                        "source", "redis",
                        "courseId", Long.valueOf(String.valueOf(hash.get("course_id"))),
                        "lessonId", Long.valueOf(String.valueOf(hash.get("lesson_id"))),
                        "readPercent", Integer.parseInt(String.valueOf(hash.getOrDefault("read_percent", "0"))),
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
                        "activeHeading", p.getActiveHeading()
                ))
                .orElse(Collections.emptyMap());
    }

    private void upsertProgressDirect(Long userId, Long courseId, Long lessonId, int readPercent, String activeHeading, int deltaSeconds) {
        jdbcTemplate.update(
                """
                INSERT INTO user_lesson_progress
                    (user_id, course_id, lesson_id, read_percent, active_heading, stay_seconds, is_completed, last_read_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, NOW())
                ON CONFLICT (user_id, lesson_id) DO UPDATE SET
                    course_id      = EXCLUDED.course_id,
                    read_percent   = GREATEST(user_lesson_progress.read_percent, EXCLUDED.read_percent),
                    active_heading = CASE WHEN EXCLUDED.active_heading <> '' THEN EXCLUDED.active_heading ELSE user_lesson_progress.active_heading END,
                    stay_seconds   = user_lesson_progress.stay_seconds + ?,
                    is_completed   = user_lesson_progress.is_completed OR EXCLUDED.is_completed,
                    last_read_at   = NOW()
                """,
                userId, courseId, lessonId, readPercent, activeHeading, deltaSeconds, readPercent >= 90, deltaSeconds
        );
    }
}
