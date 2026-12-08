package com.zhiyuan.repository;

import com.zhiyuan.entity.Course;
import org.springframework.data.jpa.repository.JpaRepository;
import java.util.List;

public interface CourseRepository extends JpaRepository<Course, Long> {
    List<Course> findByStatusOrderByIdAsc(String status);
}
