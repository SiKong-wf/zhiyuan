package com.zhiyuan.dto;

import jakarta.validation.constraints.Max;
import jakarta.validation.constraints.Min;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Size;

public final class ProgressDtos {
    private ProgressDtos() {}

    public record HeartbeatRequest(
            @NotNull(message = "courseId 不能为空")
            Long courseId,

            @NotNull(message = "lessonId 不能为空")
            Long lessonId,

            @Min(value = 0, message = "阅读进度不能小于 0")
            @Max(value = 100, message = "阅读进度不能大于 100")
            Integer readPercent,

            @Size(max = 180, message = "小节标题过长")
            String activeHeading,

            @Min(value = 0, message = "停留时长增量不能为负数")
            @Max(value = 3600, message = "单次停留时长增量不能超过 3600 秒")
            Integer deltaSeconds,

            Long eventTimeMs
    ) {
        public HeartbeatRequest(Long courseId, Long lessonId, Integer readPercent, String activeHeading, Integer deltaSeconds) {
            this(courseId, lessonId, readPercent, activeHeading, deltaSeconds, null);
        }
    }

    public record CompleteLessonRequest(
            @NotNull(message = "courseId 不能为空")
            Long courseId,

            @NotNull(message = "lessonId 不能为空")
            Long lessonId,

            Boolean completed
    ) {}

    public record BenchmarkRequest(
            @Min(value = 20, message = "总请求数至少为 20")
            @Max(value = 2000, message = "总请求数不能超过 2000")
            Integer totalRequests,

            @Min(value = 1, message = "模拟用户数至少为 1")
            @Max(value = 50, message = "模拟用户数不能超过 50")
            Integer simulatedUsers
    ) {}
}
