package com.zhiyuan.entity;

import jakarta.persistence.*;
import java.time.OffsetDateTime;

@Entity
@Table(name = "user_lesson_progress")
@IdClass(UserLessonProgressId.class)
public class UserLessonProgress {
    @Id
    @Column(name = "user_id", nullable = false)
    private Long userId;

    @Column(name = "course_id", nullable = false)
    private Long courseId;

    @Id
    @Column(name = "lesson_id", nullable = false)
    private Long lessonId;

    @Column(name = "read_percent", nullable = false)
    private Integer readPercent = 0;

    @Column(name = "latest_read_percent", nullable = false)
    private Integer latestReadPercent = 0;

    @Column(name = "active_heading", nullable = false, length = 180)
    private String activeHeading = "";

    @Column(name = "stay_seconds", nullable = false)
    private Integer staySeconds = 0;

    @Column(name = "is_completed", nullable = false)
    private Boolean isCompleted = false;

    @Column(name = "last_read_at", nullable = false)
    private OffsetDateTime lastReadAt = OffsetDateTime.now();

    public Long getUserId() { return userId; }
    public void setUserId(Long userId) { this.userId = userId; }
    public Long getCourseId() { return courseId; }
    public void setCourseId(Long courseId) { this.courseId = courseId; }
    public Long getLessonId() { return lessonId; }
    public void setLessonId(Long lessonId) { this.lessonId = lessonId; }
    public Integer getReadPercent() { return readPercent; }
    public void setReadPercent(Integer readPercent) { this.readPercent = readPercent; }
    public Integer getLatestReadPercent() { return latestReadPercent; }
    public void setLatestReadPercent(Integer latestReadPercent) { this.latestReadPercent = latestReadPercent; }
    public String getActiveHeading() { return activeHeading; }
    public void setActiveHeading(String activeHeading) { this.activeHeading = activeHeading; }
    public Integer getStaySeconds() { return staySeconds; }
    public void setStaySeconds(Integer staySeconds) { this.staySeconds = staySeconds; }
    public Boolean getIsCompleted() { return isCompleted; }
    public void setIsCompleted(Boolean isCompleted) { this.isCompleted = isCompleted; }
    public OffsetDateTime getLastReadAt() { return lastReadAt; }
    public void setLastReadAt(OffsetDateTime lastReadAt) { this.lastReadAt = lastReadAt; }
}
