package com.zhiyuan.dto;

import jakarta.validation.constraints.Max;
import jakarta.validation.constraints.Min;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Size;

public final class CourseDtos {
    private CourseDtos() {}

    public record PurchaseToggleRequest(
            @NotNull(message = "courseId 不能为空")
            Long courseId,
            boolean purchased
    ) {}

    public record CreateCourseRequest(
            @NotBlank(message = "课程标题不能为空")
            @Size(max = 128, message = "课程标题不能超过 128 字")
            String title,

            @Size(max = 256, message = "课程副标题不能超过 256 字")
            String subtitle,

            Boolean isFree,

            @Min(value = 0, message = "价格不能为负数")
            @Max(value = 10000000, message = "价格超出允许范围")
            Integer priceCents
    ) {}

    public record UpdateLessonRequest(
            @Size(max = 128, message = "课时标题不能超过 128 字")
            String title,
            Boolean isFree,
            String markdownContent
    ) {}
}
