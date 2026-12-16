package com.zhiyuan.exception;

import java.time.OffsetDateTime;
import java.util.Map;

public record ApiErrorResponse(
        int status,
        String code,
        String message,
        String traceId,
        String timestamp,
        Map<String, String> fieldErrors
) {
    public static ApiErrorResponse of(int status, String code, String message, String traceId) {
        return new ApiErrorResponse(status, code, message, traceId, OffsetDateTime.now().toString(), null);
    }

    public static ApiErrorResponse withFields(
            int status,
            String code,
            String message,
            String traceId,
            Map<String, String> fieldErrors
    ) {
        return new ApiErrorResponse(status, code, message, traceId, OffsetDateTime.now().toString(), fieldErrors);
    }
}
