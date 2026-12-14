package com.zhiyuan.entity;

import jakarta.persistence.*;
import java.time.OffsetDateTime;

@Entity
@Table(name = "rag_ingest_jobs")
public class RagIngestJob {
    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(name = "course_id", nullable = false)
    private Long courseId;

    @Column(name = "lesson_id")
    private Long lessonId;

    @Column(name = "job_type", nullable = false, length = 24)
    private String jobType = "LESSON_SYNC";

    @Column(name = "parent_job_id")
    private Long parentJobId;

    @Column(name = "total_lessons", nullable = false)
    private Integer totalLessons = 0;

    @Column(name = "processed_lessons", nullable = false)
    private Integer processedLessons = 0;

    @Column(name = "file_name", nullable = false, length = 256)
    private String fileName = "";

    @Column(name = "source_format", nullable = false, length = 24)
    private String sourceFormat = "MARKDOWN";

    @Column(nullable = false, length = 24)
    private String status = "PENDING";

    @Column(name = "parent_count", nullable = false)
    private Integer parentCount = 0;

    @Column(name = "child_count", nullable = false)
    private Integer childCount = 0;

    @Column(name = "elapsed_ms", nullable = false)
    private Integer elapsedMs = 0;

    @Column(name = "error_message", nullable = false, columnDefinition = "TEXT")
    private String errorMessage = "";

    @Column(name = "created_at", nullable = false)
    private OffsetDateTime createdAt = OffsetDateTime.now();

    @Column(name = "updated_at", nullable = false)
    private OffsetDateTime updatedAt = OffsetDateTime.now();

    public Long getId() { return id; }
    public void setId(Long id) { this.id = id; }
    public Long getCourseId() { return courseId; }
    public void setCourseId(Long courseId) { this.courseId = courseId; }
    public Long getLessonId() { return lessonId; }
    public void setLessonId(Long lessonId) { this.lessonId = lessonId; }
    public String getJobType() { return jobType; }
    public void setJobType(String jobType) { this.jobType = jobType; }
    public Long getParentJobId() { return parentJobId; }
    public void setParentJobId(Long parentJobId) { this.parentJobId = parentJobId; }
    public Integer getTotalLessons() { return totalLessons; }
    public void setTotalLessons(Integer totalLessons) { this.totalLessons = totalLessons; }
    public Integer getProcessedLessons() { return processedLessons; }
    public void setProcessedLessons(Integer processedLessons) { this.processedLessons = processedLessons; }
    public String getFileName() { return fileName; }
    public void setFileName(String fileName) { this.fileName = fileName; }
    public String getSourceFormat() { return sourceFormat; }
    public void setSourceFormat(String sourceFormat) { this.sourceFormat = sourceFormat; }
    public String getStatus() { return status; }
    public void setStatus(String status) { this.status = status; }
    public Integer getParentCount() { return parentCount; }
    public void setParentCount(Integer parentCount) { this.parentCount = parentCount; }
    public Integer getChildCount() { return childCount; }
    public void setChildCount(Integer childCount) { this.childCount = childCount; }
    public Integer getElapsedMs() { return elapsedMs; }
    public void setElapsedMs(Integer elapsedMs) { this.elapsedMs = elapsedMs; }
    public String getErrorMessage() { return errorMessage; }
    public void setErrorMessage(String errorMessage) { this.errorMessage = errorMessage; }
    public OffsetDateTime getCreatedAt() { return createdAt; }
    public void setCreatedAt(OffsetDateTime createdAt) { this.createdAt = createdAt; }
    public OffsetDateTime getUpdatedAt() { return updatedAt; }
    public void setUpdatedAt(OffsetDateTime updatedAt) { this.updatedAt = updatedAt; }
}
