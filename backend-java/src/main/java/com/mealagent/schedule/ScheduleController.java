package com.mealagent.schedule;

import com.mealagent.common.ApiResponse;
import lombok.Data;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.web.bind.annotation.*;

import java.util.List;

/**
 * 调度 REST API (按 ADR 0002 §1: /api/v1/schedules)
 * <p>
 * 多租户: 所有请求必须带 userId (生产从 JWT claims 取, 这里参数化便于阶段 3 联调)
 * <p>
 * TODO: 接入 JwtAuthFilter 后改 {@code @AuthenticationPrincipal Long userId}
 */
@Slf4j
@RestController
@RequestMapping("/api/v1/schedules")
@RequiredArgsConstructor
public class ScheduleController {

    private final ScheduleJobService jobService;
    private final ScheduleInstanceService instanceService;

    @GetMapping
    public ApiResponse<List<ScheduleJob>> list(@RequestHeader("X-User-Id") Long userId) {
        return ApiResponse.ok(jobService.listByUser(userId));
    }

    @GetMapping("/{id}")
    public ApiResponse<ScheduleJob> get(@RequestHeader("X-User-Id") Long userId,
                                        @PathVariable Long id) {
        return ApiResponse.ok(jobService.get(userId, id));
    }

    @PostMapping
    public ApiResponse<ScheduleJob> create(@RequestHeader("X-User-Id") Long userId,
                                           @RequestBody CreateScheduleRequest req) {
        ScheduleJob job = jobService.create(userId, req.getName(), req.getCronExpr(), req.getMealType());
        return ApiResponse.ok(job);
    }

    @PutMapping("/{id}")
    public ApiResponse<ScheduleJob> update(@RequestHeader("X-User-Id") Long userId,
                                           @PathVariable Long id,
                                           @RequestBody UpdateScheduleRequest req) {
        ScheduleJob job = jobService.update(userId, id, req.getName(), req.getCronExpr(), req.getEnabled());
        return ApiResponse.ok(job);
    }

    @DeleteMapping("/{id}")
    public ApiResponse<Void> delete(@RequestHeader("X-User-Id") Long userId,
                                     @PathVariable Long id) {
        jobService.delete(userId, id);
        return ApiResponse.ok(null);
    }

    @GetMapping("/{id}/instances")
    public ApiResponse<List<ScheduleInstance>> listInstances(@RequestHeader("X-User-Id") Long userId,
                                                              @PathVariable Long id) {
        List<ScheduleInstance> list = instanceService.findDueRetries(java.time.LocalDateTime.now());
        return ApiResponse.ok(list.stream()
                .filter(i -> id.equals(i.getJobId()) && userId.equals(i.getUserId()))
                .toList());
    }

    // ---------- DTO ----------

    @Data
    public static class CreateScheduleRequest {
        private String name;
        private String cronExpr;
        private String mealType;
    }

    @Data
    public static class UpdateScheduleRequest {
        private String name;
        private String cronExpr;
        private Boolean enabled;
    }
}
