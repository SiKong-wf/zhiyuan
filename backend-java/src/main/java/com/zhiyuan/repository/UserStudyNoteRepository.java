package com.zhiyuan.repository;

import com.zhiyuan.entity.UserStudyNote;
import org.springframework.data.jpa.repository.JpaRepository;
import java.util.List;

public interface UserStudyNoteRepository extends JpaRepository<UserStudyNote, Long> {
    List<UserStudyNote> findByUserIdAndLessonIdOrderByCreatedAtDesc(Long userId, Long lessonId);
    List<UserStudyNote> findByUserIdOrderByCreatedAtDesc(Long userId);
}
