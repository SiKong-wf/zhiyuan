package com.zhiyuan.controller;

import com.zhiyuan.service.RateLimitQuotaService;
import org.springframework.web.bind.annotation.*;

import java.util.Map;

@RestController
@RequestMapping("/api")
public class QuotaController {

    private final RateLimitQuotaService quotaService;

    public QuotaController(RateLimitQuotaService quotaService) {
        this.quotaService = quotaService;
    }

    @GetMapping("/quota/me")
    public Map<String, Object> myQuota(
            @RequestHeader(value = "X-User-Id", defaultValue = "1001") Long userId
    ) {
        return quotaService.getQuotaSummary(userId);
    }

    @PostMapping("/internal/ratelimit/check")
    public Map<String, Object> checkRateLimit(
            @RequestHeader(value = "X-User-Id", defaultValue = "1001") Long userId
    ) {
        return quotaService.checkAndAcquireAiQuota(userId);
    }
}
