package com.zhiyuan.repository;

import com.zhiyuan.entity.Lesson;
import org.springframework.data.jpa.repository.JpaRepository;
import java.util.Collection;
import java.util.List;

public interface LessonRepository extends JpaRepository<Lesson, Long> {
    List<Lesson> findByCourseIdOrderByChapterIdAscLessonOrderAsc(Long courseId);
    List<Lesson> findByCourseIdInOrderByCourseIdAscChapterIdAscLessonOrderAsc(Collection<Long> courseIds);
    List<Lesson> findAllByOrderByCourseIdAscChapterIdAscLessonOrderAsc();
}
