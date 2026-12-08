package com.zhiyuan.repository;

import com.zhiyuan.entity.UserLessonProgress;
import com.zhiyuan.entity.UserLessonProgressId;
import org.springframework.data.jpa.repository.JpaRepository;
import java.util.List;
import java.util.Optional;

public interface UserLessonProgressRepository extends JpaRepository<UserLessonProgress, UserLessonProgressId> {
    List<UserLessonProgress> findByUserId(Long userId);
    List<UserLessonProgress> findByUserIdAndCourseId(Long userId, Long courseId);
    Optional<UserLessonProgress> findTopByUserIdOrderByLastReadAtDesc(Long userId);
}
