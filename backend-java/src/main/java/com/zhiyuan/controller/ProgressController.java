package com.zhiyuan.controller;

import com.zhiyuan.service.ProgressHeartbeatService;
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
            @RequestHeader(value = "X-User-Id", defaultValue = "1001") Long userId,
            @RequestBody Map<String, Object> body
    ) {
        Long courseId = Long.valueOf(String.valueOf(body.get("courseId")));
        Long lessonId = Long.valueOf(String.valueOf(body.get("lessonId")));
        Integer readPercent = body.get("readPercent") != null
                ? Integer.valueOf(String.valueOf(body.get("readPercent")))
                : 0;
        String activeHeading = body.get("activeHeading") != null
                ? String.valueOf(body.get("activeHeading"))
                : "";
        Integer deltaSeconds = body.get("deltaSeconds") != null
                ? Integer.valueOf(String.valueOf(body.get("deltaSeconds")))
                : 15;
        return progressService.recordHeartbeat(userId, courseId, lessonId, readPercent, activeHeading, deltaSeconds);
    }

    @PostMapping("/complete")
    public Map<String, Object> markCompleted(
            @RequestHeader(value = "X-User-Id", defaultValue = "1001") Long userId,
            @RequestBody Map<String, Object> body
    ) {
        Long courseId = Long.valueOf(String.valueOf(body.get("courseId")));
        Long lessonId = Long.valueOf(String.valueOf(body.get("lessonId")));
        boolean completed = Boolean.parseBoolean(String.valueOf(body.getOrDefault("completed", true)));
        return progressService.markCompleted(userId, courseId, lessonId, completed);
    }

    @GetMapping("/current")
    public Map<String, Object> getCurrent(
            @RequestHeader(value = "X-User-Id", defaultValue = "1001") Long userId
    ) {
        return progressService.getCurrentSnapshot(userId);
    }

    @GetMapping("/stats")
    public Map<String, Object> getCoalescingStats() {
        return progressService.getCoalescingStats();
    }

    @PostMapping("/benchmark")
    public Map<String, Object> runBenchmark(@RequestBody(required = false) Map<String, Object> body) {
        int requests = body != null && body.get("totalRequests") != null
                ? Integer.parseInt(String.valueOf(body.get("totalRequests")))
                : 300;
        int users = body != null && body.get("simulatedUsers") != null
                ? Integer.parseInt(String.valueOf(body.get("simulatedUsers")))
                : 10;
        return progressService.runCoalescingBenchmark(requests, users);
    }
}
