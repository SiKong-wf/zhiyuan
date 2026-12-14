package com.zhiyuan.controller;

import com.zhiyuan.entity.Lesson;
import com.zhiyuan.entity.RagIngestJob;
import com.zhiyuan.service.CourseService;
import org.springframework.web.bind.annotation.*;
import org.springframework.web.multipart.MultipartFile;

import java.util.List;
import java.util.Map;

@RestController
@RequestMapping("/api/admin")
public class AdminLessonController {

    private final CourseService courseService;

    public AdminLessonController(CourseService courseService) {
        this.courseService = courseService;
    }

    @GetMapping("/lessons")
    public List<Map<String, Object>> listAll() {
        return courseService.listAllLessonsForAdmin();
    }

    @GetMapping("/lessons/{lessonId}")
    public Lesson getLessonRaw(@PathVariable Long lessonId) {
        return courseService.getLessonRaw(lessonId);
    }

    @PutMapping("/lessons/{lessonId}")
    public Map<String, Object> updateLesson(
            @PathVariable Long lessonId,
            @RequestBody Map<String, Object> body
    ) {
        String title = body.get("title") != null ? String.valueOf(body.get("title")) : null;
        Boolean isFree = body.get("isFree") != null ? Boolean.valueOf(String.valueOf(body.get("isFree"))) : null;
        String markdownContent = body.get("markdownContent") != null ? String.valueOf(body.get("markdownContent")) : null;
        return courseService.updateLessonAndPublishSync(lessonId, title, isFree, markdownContent);
    }

    @PostMapping("/lessons/{lessonId}/upload")
    public Map<String, Object> uploadLessonDocument(
            @PathVariable Long lessonId,
            @RequestParam("file") MultipartFile file
    ) throws Exception {
        return courseService.uploadLessonDocument(lessonId, file);
    }

    @GetMapping("/courses")
    public List<Map<String, Object>> listAllCourses() {
        return courseService.listAllCoursesForAdmin();
    }

    @PostMapping("/courses")
    public Map<String, Object> createCourse(@RequestBody Map<String, Object> body) {
        String title = body.get("title") != null ? String.valueOf(body.get("title")) : null;
        String subtitle = body.get("subtitle") != null ? String.valueOf(body.get("subtitle")) : "";
        Boolean isFree = body.get("isFree") != null ? Boolean.valueOf(String.valueOf(body.get("isFree"))) : false;
        Integer priceCents = 0;
        if (body.get("priceCents") != null && !String.valueOf(body.get("priceCents")).isBlank()) {
            priceCents = Integer.valueOf(String.valueOf(body.get("priceCents")));
        }
        return courseService.createCourse(title, subtitle, isFree, priceCents);
    }

    @PostMapping("/courses/{courseId}/import-book")
    public Map<String, Object> importBook(
            @PathVariable Long courseId,
            @RequestParam("file") MultipartFile file,
            @RequestParam(name = "importMode", defaultValue = "APPEND") String importMode,
            @RequestParam(name = "freeFirstLesson", defaultValue = "true") boolean freeFirstLesson
    ) throws Exception {
        return courseService.importBookForCourse(courseId, file, importMode, freeFirstLesson);
    }

    @GetMapping("/ingest-jobs")
    public List<Map<String, Object>> listIngestJobs() {
        return courseService.listRecentIngestJobsWithChildren();
    }

    @PostMapping("/ingest-jobs/{jobId}/retry")
    public Map<String, Object> retryIngestJob(@PathVariable Long jobId) {
        return courseService.retryIngestJob(jobId);
    }
}
