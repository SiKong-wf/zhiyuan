package com.zhiyuan.repository;

import com.zhiyuan.entity.UserCoursePurchase;
import org.springframework.data.jpa.repository.JpaRepository;
import java.util.List;
import java.util.Optional;

public interface UserCoursePurchaseRepository extends JpaRepository<UserCoursePurchase, Long> {
    List<UserCoursePurchase> findByUserIdAndStatus(Long userId, String status);
    Optional<UserCoursePurchase> findByUserIdAndCourseId(Long userId, Long courseId);
}
