package com.zhiyuan.controller;

import com.zhiyuan.dto.ProgressDtos.BenchmarkRequest;
import com.zhiyuan.dto.ProgressDtos.CompleteLessonRequest;
import com.zhiyuan.dto.ProgressDtos.HeartbeatRequest;
import com.zhiyuan.security.AuthenticatedUser;
import com.zhiyuan.service.ProgressHeartbeatService;
import jakarta.validation.Valid;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.web.bind.annotation.*;

import java.util.Map;

@RestController
@RequestMapping("/api/progress")
public class ProgressController {

    private final ProgressHeartbeatService progressService;

    public ProgressController(ProgressHeartbeatService progressService) {
        this.progressService = progressService;
    }

    @PostMapping("/heartbeat")
    public Map<String, Object> heartbeat(
            @AuthenticationPrincipal AuthenticatedUser user,
            @Valid @RequestBody HeartbeatRequest body
    ) {
        return progressService.recordHeartbeat(
                user.userId(),
                body.courseId(),
                body.lessonId(),
                body.readPercent() != null ? body.readPercent() : 0,
                body.activeHeading() != null ? body.activeHeading() : "",
                body.deltaSeconds() != null ? body.deltaSeconds() : 15,
                body.eventTimeMs()
        );
    }

    @PostMapping("/complete")
    public Map<String, Object> markCompleted(
            @AuthenticationPrincipal AuthenticatedUser user,
            @Valid @RequestBody CompleteLessonRequest body
    ) {
        boolean completed = body.completed() == null || body.completed();
        return progressService.markCompleted(user.userId(), body.courseId(), body.lessonId(), completed);
    }

    @GetMapping("/current")
    public Map<String, Object> getCurrent(@AuthenticationPrincipal AuthenticatedUser user) {
        return progressService.getCurrentSnapshot(user.userId());
    }

    @GetMapping("/stats")
    public Map<String, Object> getCoalescingStats() {
        return progressService.getCoalescingStats();
    }

    @PostMapping("/benchmark")
    public Map<String, Object> runBenchmark(@Valid @RequestBody(required = false) BenchmarkRequest body) {
        int requests = body != null && body.totalRequests() != null ? body.totalRequests() : 300;
        int users = body != null && body.simulatedUsers() != null ? body.simulatedUsers() : 10;
        return progressService.runCoalescingBenchmark(requests, users);
    }
}
