package com.zhiyuan.controller;

import com.zhiyuan.dto.CourseDtos.CreateCourseRequest;
import com.zhiyuan.dto.CourseDtos.UpdateLessonRequest;
import com.zhiyuan.entity.Lesson;
import com.zhiyuan.service.CourseService;
import jakarta.validation.Valid;
import org.springframework.http.HttpStatus;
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
            @Valid @RequestBody UpdateLessonRequest body
    ) {
        return courseService.updateLessonAndPublishSync(lessonId, body.title(), body.isFree(), body.markdownContent());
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
    @ResponseStatus(HttpStatus.CREATED)
    public Map<String, Object> createCourse(@Valid @RequestBody CreateCourseRequest body) {
        return courseService.createCourse(
                body.title(),
                body.subtitle() != null ? body.subtitle() : "",
                Boolean.TRUE.equals(body.isFree()),
                body.priceCents() != null ? body.priceCents() : 0
        );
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
