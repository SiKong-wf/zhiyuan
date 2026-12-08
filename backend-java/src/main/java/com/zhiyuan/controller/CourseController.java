package com.zhiyuan.controller;

import com.zhiyuan.service.CourseService;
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
    public List<Map<String, Object>> listCourses(
            @RequestHeader(value = "X-User-Id", defaultValue = "1001") Long userId
    ) {
        return courseService.listCoursesForUser(userId);
    }

    @GetMapping("/courses/{courseId}")
    public Map<String, Object> getCourseDetail(
            @RequestHeader(value = "X-User-Id", defaultValue = "1001") Long userId,
            @PathVariable Long courseId
    ) {
        return courseService.getCourseDetail(userId, courseId);
    }

    @GetMapping("/courses/{courseId}/lessons/{lessonId}")
    public Map<String, Object> getLessonDetail(
            @RequestHeader(value = "X-User-Id", defaultValue = "1001") Long userId,
            @PathVariable Long courseId,
            @PathVariable Long lessonId
    ) {
        return courseService.getLessonDetail(userId, courseId, lessonId);
    }

    @GetMapping("/demo/users")
    public List<Map<String, Object>> listDemoUsers() {
        return List.of(
                Map.of(
                        "userId", 1001L,
                        "name", "小明",
                        "roleLabel", "已购学员",
                        "description", "已购《Redis 实战》，未购《消息队列》",
                        "purchasedCourseIds", courseService.getPurchasedCourseIds(1001L)
                ),
                Map.of(
                        "userId", 1002L,
                        "name", "访客",
                        "roleLabel", "未购试读",
                        "description", "仅可查看免费课与试读小节",
                        "purchasedCourseIds", courseService.getPurchasedCourseIds(1002L)
                ),
                Map.of(
                        "userId", 1003L,
                        "name", "小红",
                        "roleLabel", "全课 VIP",
                        "description", "已购全部付费专栏",
                        "purchasedCourseIds", courseService.getPurchasedCourseIds(1003L)
                )
        );
    }

    @PostMapping("/demo/purchase")
    public Map<String, Object> toggleDemoPurchase(
            @RequestHeader(value = "X-User-Id", defaultValue = "1001") Long userId,
            @RequestBody Map<String, Object> body
    ) {
        Long courseId = Long.valueOf(String.valueOf(body.get("courseId")));
        boolean purchased = Boolean.parseBoolean(String.valueOf(body.getOrDefault("purchased", true)));
        return courseService.toggleDemoPurchase(userId, courseId, purchased);
    }
}
