package com.zhiyuan.service;

import com.zhiyuan.entity.Course;
import com.zhiyuan.entity.Lesson;
import com.zhiyuan.repository.CourseRepository;
import com.zhiyuan.repository.LessonRepository;
import com.zhiyuan.repository.RagIngestJobRepository;
import com.zhiyuan.repository.UserCoursePurchaseRepository;
import com.zhiyuan.repository.UserLessonProgressRepository;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;
import org.springframework.data.redis.core.SetOperations;
import org.springframework.data.redis.core.StringRedisTemplate;

import java.util.Collections;
import java.util.List;
import java.util.Map;
import java.util.Set;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

@ExtendWith(MockitoExtension.class)
class CourseServiceTest {

    @Mock private CourseRepository courseRepository;
    @Mock private LessonRepository lessonRepository;
    @Mock private UserCoursePurchaseRepository purchaseRepository;
    @Mock private UserLessonProgressRepository progressRepository;
    @Mock private RagIngestJobRepository ingestJobRepository;
    @Mock private StringRedisTemplate redisTemplate;
    @Mock private OutboxService outboxService;
    @Mock private SetOperations<String, String> setOps;

    private CourseService courseService;

    @BeforeEach
    void setUp() {
        courseService = new CourseService(
                courseRepository,
                lessonRepository,
                purchaseRepository,
                progressRepository,
                ingestJobRepository,
                redisTemplate,
                outboxService
        );
    }

    @Test
    void listCoursesForUser_batchesLessonQueriesToEliminateNPlusOne() {
        Course c1 = new Course();
        c1.setId(1L);
        c1.setTitle("Redis 实战");
        c1.setIsFree(false);
        Course c2 = new Course();
        c2.setId(2L);
        c2.setTitle("RabbitMQ 实战");
        c2.setIsFree(true);

        Lesson l1 = new Lesson();
        l1.setId(101L);
        l1.setCourseId(1L);
        Lesson l2 = new Lesson();
        l2.setId(201L);
        l2.setCourseId(2L);

        when(courseRepository.findByStatusOrderByIdAsc("PUBLISHED")).thenReturn(List.of(c1, c2));
        when(redisTemplate.opsForSet()).thenReturn(setOps);
        when(setOps.members("auth:purchased:1001")).thenReturn(Set.of("1"));
        when(progressRepository.findByUserId(1001L)).thenReturn(Collections.emptyList());
        when(lessonRepository.findByCourseIdInOrderByCourseIdAscChapterIdAscLessonOrderAsc(List.of(1L, 2L)))
                .thenReturn(List.of(l1, l2));

        List<Map<String, Object>> list = courseService.listCoursesForUser(1001L);

        assertEquals(2, list.size());
        assertEquals(1, list.get(0).get("totalLessons"));
        assertEquals(true, list.get(0).get("purchased"));
        assertEquals(1, list.get(1).get("totalLessons"));
        assertEquals(true, list.get(1).get("purchased"));

        // Must execute single IN query, never N per-course queries
        verify(lessonRepository, times(1)).findByCourseIdInOrderByCourseIdAscChapterIdAscLessonOrderAsc(List.of(1L, 2L));
        verify(lessonRepository, never()).findByCourseIdOrderByChapterIdAscLessonOrderAsc(anyLong());
    }

    @Test
    void getPurchasedCourseIds_cachesEmptySentinelToPreventCachePenetration() {
        when(redisTemplate.opsForSet()).thenReturn(setOps);
        when(setOps.members("auth:purchased:1002")).thenReturn(Collections.emptySet());
        when(purchaseRepository.findByUserIdAndStatus(1002L, "ACTIVE")).thenReturn(Collections.emptyList());

        Set<Long> ids = courseService.getPurchasedCourseIds(1002L);

        assertTrue(ids.isEmpty());
        verify(setOps).add("auth:purchased:1002", "__NONE__");
    }
}
