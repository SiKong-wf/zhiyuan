package com.zhiyuan.dto;

import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Pattern;
import jakarta.validation.constraints.Size;

public final class NoteDtos {
    private NoteDtos() {}

    public record CreateNoteRequest(
            @NotNull(message = "courseId 不能为空")
            Long courseId,

            @NotNull(message = "lessonId 不能为空")
            Long lessonId,

            @Pattern(regexp = "^(NOTE|WRONG_QUESTION)$", message = "noteType 仅支持 NOTE 或 WRONG_QUESTION")
            String noteType,

            @Size(max = 180, message = "笔记标题不能超过 180 字")
            String title,

            @NotBlank(message = "笔记内容不能为空")
            @Size(max = 20000, message = "笔记内容不能超过 20000 字")
            String content
    ) {}
}
