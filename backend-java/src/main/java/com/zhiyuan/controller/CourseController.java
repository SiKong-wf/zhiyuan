package com.zhiyuan.controller;

import com.zhiyuan.dto.CourseDtos.PurchaseToggleRequest;
import com.zhiyuan.security.AuthenticatedUser;
import com.zhiyuan.service.CourseService;
import jakarta.validation.Valid;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.web.bind.annotation.*;

import java.util.List;
import java.util.Map;

@RestController
@RequestMapping("/api")
public class CourseController {

    private final CourseService courseService;

    public CourseController(CourseService courseService) {
        this.courseService = courseService;
    }

    @GetMapping("/courses")
    public List<Map<String, Object>> listCourses(@AuthenticationPrincipal AuthenticatedUser user) {
        return courseService.listCoursesForUser(user.userId());
    }

    @GetMapping("/courses/{courseId}")
    public Map<String, Object> getCourseDetail(
            @AuthenticationPrincipal AuthenticatedUser user,
            @PathVariable Long courseId
    ) {
        return courseService.getCourseDetail(user.userId(), courseId);
    }

    @GetMapping("/courses/{courseId}/lessons/{lessonId}")
    public Map<String, Object> getLessonDetail(
            @AuthenticationPrincipal AuthenticatedUser user,
            @PathVariable Long courseId,
            @PathVariable Long lessonId
    ) {
        return courseService.getLessonDetail(user.userId(), courseId, lessonId);
    }

    @PostMapping("/demo/purchase")
    public Map<String, Object> toggleDemoPurchase(
            @AuthenticationPrincipal AuthenticatedUser user,
            @Valid @RequestBody PurchaseToggleRequest body
    ) {
        return courseService.toggleDemoPurchase(user.userId(), body.courseId(), body.purchased());
    }
}
