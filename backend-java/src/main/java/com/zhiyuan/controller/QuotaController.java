package com.zhiyuan.controller;

import com.zhiyuan.security.AuthenticatedUser;
import com.zhiyuan.service.RateLimitQuotaService;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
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
    public Map<String, Object> myQuota(@AuthenticationPrincipal AuthenticatedUser user) {
        return quotaService.getQuotaSummary(user.userId());
    }

    @PostMapping("/internal/ratelimit/check")
    public Map<String, Object> checkRateLimit(@AuthenticationPrincipal AuthenticatedUser user) {
        return quotaService.checkAndAcquireAiQuota(user.userId());
    }
}
