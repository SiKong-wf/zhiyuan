package com.zhiyuan.service;

import com.zhiyuan.entity.UserLessonProgress;
import com.zhiyuan.entity.UserLessonProgressId;
import com.zhiyuan.repository.UserLessonProgressRepository;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.core.io.ClassPathResource;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.data.redis.core.script.DefaultRedisScript;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.time.Duration;
import java.time.OffsetDateTime;
import java.util.*;
import java.util.concurrent.*;

@Service
public class ProgressHeartbeatService {
    private static final Logger log = LoggerFactory.getLogger(ProgressHeartbeatService.class);
    private static final String USER_SNAPSHOT_PREFIX = "progress:user:";
    private static final String DIRTY_SET_KEY = "progress:dirty_entries";
    private static final String FLUSH_LOCK_KEY = "zhiyuan:lock:progress:flush";
    private static final String METRIC_HEARTBEATS_KEY = "zhiyuan:metrics:heartbeat:total";
    private static final String METRIC_DB_FLUSHES_KEY = "zhiyuan:metrics:heartbeat:db_flushes";

    private final StringRedisTemplate redisTemplate;
    private final UserLessonProgressRepository progressRepository;
    private final DefaultRedisScript<Long> unlockScript;

    public ProgressHeartbeatService(
            StringRedisTemplate redisTemplate,
            UserLessonProgressRepository progressRepository
    ) {
        this.redisTemplate = redisTemplate;
        this.progressRepository = progressRepository;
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
     * Multi-instance safe batch coalescing flush protected by Redis distributed lock + atomic unlock.lua
     */
    @Scheduled(fixedDelay = 30000)
    @Transactional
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

        int flushed = 0;
        try {
            Set<String> dirtyEntries = redisTemplate.opsForSet().members(DIRTY_SET_KEY);
            if (dirtyEntries == null || dirtyEntries.isEmpty()) {
                return 0;
            }

            for (String entry : dirtyEntries) {
                String[] parts = entry.split(":");
                if (parts.length != 2) continue;
                try {
                    Long userId = Long.valueOf(parts[0]);
                    Long lessonId = Long.valueOf(parts[1]);
                    String lessonKey = USER_SNAPSHOT_PREFIX + userId + ":lesson:" + lessonId;
                    Map<Object, Object> hash = redisTemplate.opsForHash().entries(lessonKey);
                    if (hash.isEmpty()) {
                        redisTemplate.opsForSet().remove(DIRTY_SET_KEY, entry);
                        continue;
                    }
                    Long courseId = Long.valueOf(String.valueOf(hash.get("course_id")));
                    int readPercent = Integer.parseInt(String.valueOf(hash.getOrDefault("read_percent", "0")));
                    String activeHeading = String.valueOf(hash.getOrDefault("active_heading", ""));
                    int staySeconds = Integer.parseInt(String.valueOf(hash.getOrDefault("stay_seconds", "0")));

                    UserLessonProgress entity = progressRepository.findById(new UserLessonProgressId(userId, lessonId))
                            .orElseGet(() -> {
                                UserLessonProgress p = new UserLessonProgress();
                                p.setUserId(userId);
                                p.setCourseId(courseId);
                                p.setLessonId(lessonId);
                                return p;
                            });
                    entity.setCourseId(courseId);
                    entity.setReadPercent(Math.max(entity.getReadPercent(), readPercent));
                    if (!activeHeading.isBlank()) {
                        entity.setActiveHeading(activeHeading);
                    }
                    entity.setStaySeconds(Math.max(entity.getStaySeconds(), staySeconds));
                    if (readPercent >= 90) {
                        entity.setIsCompleted(true);
                    }
                    entity.setLastReadAt(OffsetDateTime.now());
                    progressRepository.save(entity);

                    redisTemplate.opsForSet().remove(DIRTY_SET_KEY, entry);
                    flushed++;
                } catch (Exception e) {
                    log.warn("Failed to flush progress entry {}: {}", entry, e.getMessage());
                }
            }
            if (flushed > 0) {
                redisTemplate.opsForValue().increment(METRIC_DB_FLUSHES_KEY, flushed);
                log.info("Flushed {} coalesced reading snapshots to PostgreSQL (lock={})", flushed, lockToken.substring(0, 8));
            }
        } finally {
            try {
                redisTemplate.execute(unlockScript, List.of(FLUSH_LOCK_KEY), lockToken);
            } catch (Exception ignored) {
            }
        }
        return flushed;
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
     * coalesced via Redis Hash and flushed once to PostgreSQL.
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
        UserLessonProgress entity = progressRepository.findById(new UserLessonProgressId(userId, lessonId))
                .orElseGet(() -> {
                    UserLessonProgress p = new UserLessonProgress();
                    p.setUserId(userId);
                    p.setCourseId(courseId);
                    p.setLessonId(lessonId);
                    return p;
                });
        entity.setCourseId(courseId);
        entity.setReadPercent(Math.max(entity.getReadPercent(), readPercent));
        entity.setActiveHeading(activeHeading);
        entity.setStaySeconds(entity.getStaySeconds() + deltaSeconds);
        if (readPercent >= 90) {
            entity.setIsCompleted(true);
        }
        entity.setLastReadAt(OffsetDateTime.now());
        progressRepository.save(entity);
    }
}
