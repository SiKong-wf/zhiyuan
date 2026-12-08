package com.zhiyuan.service;

import com.zhiyuan.entity.Course;
import com.zhiyuan.entity.Lesson;
import com.zhiyuan.entity.RagIngestJob;
import com.zhiyuan.entity.UserCoursePurchase;
import com.zhiyuan.entity.UserLessonProgress;
import com.zhiyuan.repository.CourseRepository;
import com.zhiyuan.repository.LessonRepository;
import com.zhiyuan.repository.RagIngestJobRepository;
import com.zhiyuan.repository.UserCoursePurchaseRepository;
import com.zhiyuan.repository.UserLessonProgressRepository;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.amqp.rabbit.core.RabbitTemplate;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.multipart.MultipartFile;

import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.security.MessageDigest;
import java.time.Duration;
import java.time.OffsetDateTime;
import java.util.*;
import java.util.stream.Collectors;

@Service
public class CourseService {
    private static final Logger log = LoggerFactory.getLogger(CourseService.class);
    private static final String PURCHASED_KEY_PREFIX = "auth:purchased:";
    private static final String EMPTY_SENTINEL = "__NONE__";

    private final CourseRepository courseRepository;
    private final LessonRepository lessonRepository;
    private final UserCoursePurchaseRepository purchaseRepository;
    private final UserLessonProgressRepository progressRepository;
    private final RagIngestJobRepository ingestJobRepository;
    private final StringRedisTemplate redisTemplate;
    private final RabbitTemplate rabbitTemplate;

    @Value("${zhiyuan.upload-dir:../uploads}")
    private String uploadDir;

    @Value("${zhiyuan.rabbit.exchange}")
    private String ragExchange;

    @Value("${zhiyuan.rabbit.routing-key-updated}")
    private String updatedRoutingKey;

    public CourseService(
            CourseRepository courseRepository,
            LessonRepository lessonRepository,
            UserCoursePurchaseRepository purchaseRepository,
            UserLessonProgressRepository progressRepository,
            RagIngestJobRepository ingestJobRepository,
            StringRedisTemplate redisTemplate,
            RabbitTemplate rabbitTemplate
    ) {
        this.courseRepository = courseRepository;
        this.lessonRepository = lessonRepository;
        this.purchaseRepository = purchaseRepository;
        this.progressRepository = progressRepository;
        this.ingestJobRepository = ingestJobRepository;
        this.redisTemplate = redisTemplate;
        this.rabbitTemplate = rabbitTemplate;
    }

    public Set<Long> getPurchasedCourseIds(Long userId) {
        String key = PURCHASED_KEY_PREFIX + userId;
        try {
            Set<String> cached = redisTemplate.opsForSet().members(key);
            if (cached != null && !cached.isEmpty()) {
                if (cached.contains(EMPTY_SENTINEL)) {
                    return Collections.emptySet();
                }
                return cached.stream().map(Long::valueOf).collect(Collectors.toSet());
            }
        } catch (Exception e) {
            log.warn("Redis read failed for purchased courses userId={}: {}", userId, e.getMessage());
        }

        Set<Long> ids = purchaseRepository.findByUserIdAndStatus(userId, "ACTIVE")
                .stream()
                .map(UserCoursePurchase::getCourseId)
                .collect(Collectors.toSet());

        try {
            redisTemplate.delete(key);
            if (ids.isEmpty()) {
                redisTemplate.opsForSet().add(key, EMPTY_SENTINEL);
            } else {
                redisTemplate.opsForSet().add(key, ids.stream().map(String::valueOf).toArray(String[]::new));
            }
            redisTemplate.expire(key, Duration.ofMinutes(10));
        } catch (Exception e) {
            log.warn("Redis write failed for purchased courses userId={}: {}", userId, e.getMessage());
        }
        return ids;
    }

    public List<Map<String, Object>> listCoursesForUser(Long userId) {
        List<Course> courses = courseRepository.findByStatusOrderByIdAsc("PUBLISHED");
        Set<Long> purchasedIds = getPurchasedCourseIds(userId);
        List<UserLessonProgress> allProgress = progressRepository.findByUserId(userId);
        Map<Long, List<UserLessonProgress>> progressByCourse = allProgress.stream()
                .collect(Collectors.groupingBy(UserLessonProgress::getCourseId));

        List<Map<String, Object>> result = new ArrayList<>();
        for (Course course : courses) {
            List<Lesson> lessons = lessonRepository.findByCourseIdOrderByChapterIdAscLessonOrderAsc(course.getId());
            List<UserLessonProgress> courseProgress = progressByCourse.getOrDefault(course.getId(), Collections.emptyList());
            long completedCount = courseProgress.stream().filter(p -> Boolean.TRUE.equals(p.getIsCompleted())).count();
            UserLessonProgress latest = courseProgress.stream()
                    .max(Comparator.comparing(UserLessonProgress::getLastReadAt))
                    .orElse(null);

            boolean isPurchased = Boolean.TRUE.equals(course.getIsFree()) || purchasedIds.contains(course.getId());
            Map<String, Object> item = new LinkedHashMap<>();
            item.put("id", course.getId());
            item.put("title", course.getTitle());
            item.put("subtitle", course.getSubtitle());
            item.put("coverTheme", course.getCoverTheme());
            item.put("isFree", course.getIsFree());
            item.put("priceCents", course.getPriceCents());
            item.put("purchased", isPurchased);
            item.put("totalLessons", lessons.size());
            item.put("completedLessons", completedCount);
            item.put("firstLessonId", lessons.isEmpty() ? null : lessons.get(0).getId());
            item.put("lastLessonId", latest != null ? latest.getLessonId() : (lessons.isEmpty() ? null : lessons.get(0).getId()));
            item.put("lastReadPercent", latest != null ? latest.getReadPercent() : 0);
            result.add(item);
        }
        return result;
    }

    public Map<String, Object> getCourseDetail(Long userId, Long courseId) {
        Course course = courseRepository.findById(courseId)
                .orElseThrow(() -> new IllegalArgumentException("Course not found: " + courseId));
        Set<Long> purchasedIds = getPurchasedCourseIds(userId);
        boolean courseOwned = Boolean.TRUE.equals(course.getIsFree()) || purchasedIds.contains(courseId);

        List<Lesson> lessons = lessonRepository.findByCourseIdOrderByChapterIdAscLessonOrderAsc(courseId);
        Map<Long, UserLessonProgress> progressMap = progressRepository.findByUserIdAndCourseId(userId, courseId)
                .stream()
                .collect(Collectors.toMap(UserLessonProgress::getLessonId, p -> p));

        List<Map<String, Object>> lessonList = new ArrayList<>();
        long completedCount = 0;
        for (Lesson lesson : lessons) {
            UserLessonProgress p = progressMap.get(lesson.getId());
            boolean completed = p != null && Boolean.TRUE.equals(p.getIsCompleted());
            if (completed) completedCount++;
            boolean canAccess = courseOwned || Boolean.TRUE.equals(lesson.getIsFree());

            Map<String, Object> l = new LinkedHashMap<>();
            l.put("id", lesson.getId());
            l.put("courseId", lesson.getCourseId());
            l.put("chapterId", lesson.getChapterId());
            l.put("chapterTitle", lesson.getChapterTitle());
            l.put("lessonOrder", lesson.getLessonOrder());
            l.put("title", lesson.getTitle());
            l.put("isFree", lesson.getIsFree());
            l.put("canAccess", canAccess);
            l.put("estimatedMinutes", lesson.getEstimatedMinutes());
            l.put("readPercent", p != null ? p.getReadPercent() : 0);
            l.put("isCompleted", completed);
            lessonList.add(l);
        }

        Map<String, Object> resp = new LinkedHashMap<>();
        resp.put("id", course.getId());
        resp.put("title", course.getTitle());
        resp.put("subtitle", course.getSubtitle());
        resp.put("coverTheme", course.getCoverTheme());
        resp.put("isFree", course.getIsFree());
        resp.put("priceCents", course.getPriceCents());
        resp.put("purchased", courseOwned);
        resp.put("totalLessons", lessons.size());
        resp.put("completedLessons", completedCount);
        resp.put("lessons", lessonList);
        return resp;
    }

    public Map<String, Object> getLessonDetail(Long userId, Long courseId, Long lessonId) {
        Course course = courseRepository.findById(courseId)
                .orElseThrow(() -> new IllegalArgumentException("Course not found: " + courseId));
        Lesson lesson = lessonRepository.findById(lessonId)
                .orElseThrow(() -> new IllegalArgumentException("Lesson not found: " + lessonId));

        Set<Long> purchasedIds = getPurchasedCourseIds(userId);
        boolean canAccess = Boolean.TRUE.equals(course.getIsFree())
                || Boolean.TRUE.equals(lesson.getIsFree())
                || purchasedIds.contains(courseId);

        UserLessonProgress progress = progressRepository.findByUserIdAndCourseId(userId, courseId)
                .stream()
                .filter(p -> p.getLessonId().equals(lessonId))
                .findFirst()
                .orElse(null);

        String content = lesson.getMarkdownContent();
        if (!canAccess && content.length() > 280) {
            content = content.substring(0, 280) + "\n\n...";
        }

        Map<String, Object> resp = new LinkedHashMap<>();
        resp.put("id", lesson.getId());
        resp.put("courseId", lesson.getCourseId());
        resp.put("courseTitle", course.getTitle());
        resp.put("chapterId", lesson.getChapterId());
        resp.put("chapterTitle", lesson.getChapterTitle());
        resp.put("lessonOrder", lesson.getLessonOrder());
        resp.put("title", lesson.getTitle());
        resp.put("isFree", lesson.getIsFree());
        resp.put("locked", !canAccess);
        resp.put("estimatedMinutes", lesson.getEstimatedMinutes());
        resp.put("markdownContent", content);
        resp.put("updatedAt", lesson.getUpdatedAt());
        resp.put("readPercent", progress != null ? progress.getReadPercent() : 0);
        resp.put("isCompleted", progress != null && Boolean.TRUE.equals(progress.getIsCompleted()));
        return resp;
    }

    @Transactional
    public Map<String, Object> toggleDemoPurchase(Long userId, Long courseId, boolean purchased) {
        Optional<UserCoursePurchase> existing = purchaseRepository.findByUserIdAndCourseId(userId, courseId);
        if (purchased) {
            UserCoursePurchase entity = existing.orElseGet(UserCoursePurchase::new);
            entity.setUserId(userId);
            entity.setCourseId(courseId);
            entity.setStatus("ACTIVE");
            entity.setPurchasedAt(OffsetDateTime.now());
            purchaseRepository.save(entity);
        } else {
            existing.ifPresent(entity -> {
                entity.setStatus("REVOKED");
                purchaseRepository.save(entity);
            });
        }
        try {
            redisTemplate.delete(PURCHASED_KEY_PREFIX + userId);
        } catch (Exception e) {
            log.warn("Failed to invalidate purchased cache for userId={}", userId);
        }
        return Map.of(
                "userId", userId,
                "courseId", courseId,
                "purchased", purchased,
                "purchasedCourseIds", getPurchasedCourseIds(userId)
        );
    }

    public List<Map<String, Object>> listAllLessonsForAdmin() {
        Map<Long, String> courseTitleMap = courseRepository.findAll()
                .stream()
                .collect(Collectors.toMap(Course::getId, Course::getTitle));
        List<Lesson> lessons = lessonRepository.findAllByOrderByCourseIdAscChapterIdAscLessonOrderAsc();
        List<Map<String, Object>> result = new ArrayList<>();
        for (Lesson lesson : lessons) {
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("id", lesson.getId());
            m.put("courseId", lesson.getCourseId());
            m.put("courseTitle", courseTitleMap.getOrDefault(lesson.getCourseId(), ""));
            m.put("chapterId", lesson.getChapterId());
            m.put("chapterTitle", lesson.getChapterTitle());
            m.put("title", lesson.getTitle());
            m.put("isFree", lesson.getIsFree());
            m.put("contentHash", lesson.getContentHash());
            m.put("updatedAt", lesson.getUpdatedAt());
            result.add(m);
        }
        return result;
    }

    public Lesson getLessonRaw(Long lessonId) {
        return lessonRepository.findById(lessonId)
                .orElseThrow(() -> new IllegalArgumentException("Lesson not found: " + lessonId));
    }

    public List<RagIngestJob> listRecentIngestJobs() {
        return ingestJobRepository.findTop20ByOrderByCreatedAtDesc();
    }

    @Transactional
    public Map<String, Object> updateLessonAndPublishSync(Long lessonId, String title, Boolean isFree, String markdownContent) {
        Lesson lesson = lessonRepository.findById(lessonId)
                .orElseThrow(() -> new IllegalArgumentException("Lesson not found: " + lessonId));
        if (title != null && !title.isBlank()) {
            lesson.setTitle(title.trim());
        }
        if (isFree != null) {
            lesson.setIsFree(isFree);
        }
        if (markdownContent != null) {
            lesson.setMarkdownContent(markdownContent);
        }
        String newHash = sha256(lesson.getTitle() + "|" + lesson.getIsFree() + "|" + lesson.getMarkdownContent());
        boolean changed = !newHash.equals(lesson.getContentHash());
        lesson.setContentHash(newHash);
        lesson.setUpdatedAt(OffsetDateTime.now());
        lessonRepository.save(lesson);

        RagIngestJob job = new RagIngestJob();
        job.setCourseId(lesson.getCourseId());
        job.setLessonId(lesson.getId());
        job.setFileName(lesson.getTitle() + ".md");
        job.setSourceFormat("MARKDOWN");
        job.setStatus("PENDING");
        job = ingestJobRepository.save(job);

        Map<String, Object> event = new LinkedHashMap<>();
        event.put("event", "course.doc.updated");
        event.put("lessonId", lesson.getId());
        event.put("courseId", lesson.getCourseId());
        event.put("contentHash", newHash);
        event.put("jobId", job.getId());

        boolean mqPublished = false;
        try {
            rabbitTemplate.convertAndSend(ragExchange, updatedRoutingKey, event);
            mqPublished = true;
            log.info("Published course.doc.updated event lessonId={} jobId={}", lesson.getId(), job.getId());
        } catch (Exception e) {
            log.warn("RabbitMQ publish failed for lessonId={}: {}", lesson.getId(), e.getMessage());
        }

        Map<String, Object> resp = new LinkedHashMap<>();
        resp.put("lessonId", lesson.getId());
        resp.put("courseId", lesson.getCourseId());
        resp.put("jobId", job.getId());
        resp.put("contentHash", newHash);
        resp.put("changed", changed);
        resp.put("mqPublished", mqPublished);
        resp.put("updatedAt", lesson.getUpdatedAt());
        return resp;
    }

    @Transactional
    public Map<String, Object> uploadLessonDocument(Long lessonId, MultipartFile file) throws Exception {
        Lesson lesson = lessonRepository.findById(lessonId)
                .orElseThrow(() -> new IllegalArgumentException("Lesson not found: " + lessonId));
        String originalName = file.getOriginalFilename() != null ? file.getOriginalFilename() : "upload.md";
        String lower = originalName.toLowerCase(Locale.ROOT);
        String format = lower.endsWith(".pdf") ? "PDF" : (lower.endsWith(".txt") ? "TEXT" : "MARKDOWN");

        Path dir = Path.of(uploadDir).toAbsolutePath().normalize();
        Files.createDirectories(dir);
        String safeFileName = "lesson-" + lessonId + "-" + System.currentTimeMillis() + "-" + originalName.replaceAll("[^a-zA-Z0-9._\\-\\u4e00-\\u9fff]", "_");
        Path targetPath = dir.resolve(safeFileName);
        file.transferTo(targetPath.toFile());

        if (!"PDF".equals(format)) {
            String textContent = Files.readString(targetPath, StandardCharsets.UTF_8);
            lesson.setMarkdownContent(textContent);
            lesson.setContentHash(sha256(lesson.getTitle() + "|" + lesson.getIsFree() + "|" + textContent));
            lesson.setUpdatedAt(OffsetDateTime.now());
            lessonRepository.save(lesson);
        }

        RagIngestJob job = new RagIngestJob();
        job.setCourseId(lesson.getCourseId());
        job.setLessonId(lesson.getId());
        job.setFileName(originalName);
        job.setSourceFormat(format);
        job.setStatus("PENDING");
        job = ingestJobRepository.save(job);

        Map<String, Object> event = new LinkedHashMap<>();
        event.put("event", "course.doc.updated");
        event.put("lessonId", lesson.getId());
        event.put("courseId", lesson.getCourseId());
        event.put("jobId", job.getId());
        event.put("sourceFormat", format);
        event.put("filePath", targetPath.toString());
        event.put("force", true);

        boolean mqPublished = false;
        try {
            rabbitTemplate.convertAndSend(ragExchange, updatedRoutingKey, event);
            mqPublished = true;
        } catch (Exception e) {
            log.warn("RabbitMQ publish failed for uploaded file jobId={}: {}", job.getId(), e.getMessage());
        }

        Map<String, Object> resp = new LinkedHashMap<>();
        resp.put("jobId", job.getId());
        resp.put("lessonId", lessonId);
        resp.put("fileName", originalName);
        resp.put("sourceFormat", format);
        resp.put("status", job.getStatus());
        resp.put("mqPublished", mqPublished);
        return resp;
    }

    public static String sha256(String input) {
        try {
            MessageDigest md = MessageDigest.getInstance("SHA-256");
            byte[] digest = md.digest(input.getBytes(StandardCharsets.UTF_8));
            StringBuilder sb = new StringBuilder();
            for (byte b : digest) {
                sb.append(String.format("%02x", b));
            }
            return sb.toString();
        } catch (Exception e) {
            throw new RuntimeException(e);
        }
    }
}
