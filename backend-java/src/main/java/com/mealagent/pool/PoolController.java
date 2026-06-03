package com.mealagent.pool;

import com.mealagent.common.ApiResponse;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.web.bind.annotation.*;

import java.util.Map;

/**
 * 模拟器池回调入口 (Python 端主动回调 Java 端)。
 * 路由: /api/v1/pool/*
 * <p>
 * 关键回调:
 *   - slot_dead: 槽位死了 (Agent 端失联), 触发业务侧失败转移
 *   - slot_state: 槽位状态变化 (DRAINING 通知上层准备迁移)
 */
@Slf4j
@RestController
@RequestMapping("/api/v1/pool")
@RequiredArgsConstructor
public class PoolController {

    private final PoolSlotService poolSlotService;

    /**
     * 槽位死亡回调 (Python 端 Agent 进程挂掉/失联 → 通知 Java 端)。
     * <p>
     * 业务处理 (ADR 0005 §2 失败转移):
     *   1. 标记该 slotId 的调度实例为 FAIL (阶段 3.4 接入)
     *   2. 触发重试 (RetryService 60s 后重排队)
     *   3. 上层告警 (阶段 4 监控)
     */
    @PostMapping("/slot-dead")
    public ApiResponse<Map<String, Object>> slotDead(@RequestBody SlotDeadRequest req) {
        log.warn("[POOL] slot_dead slotId={} reason={} userId={}", req.slotId(), req.reason(), req.userId());
        // 释放本地映射, 让下次重试能重新申请
        poolSlotService.release(req.slotId());
        // TODO 阶段 3.4: 调 ScheduleInstanceService.markFailed(slotId) + RetryService
        return ApiResponse.ok(Map.of("ok", true));
    }

    /** 槽位状态变更回调 (e.g. DRAINING) */
    @PostMapping("/slot-state")
    public ApiResponse<Map<String, Object>> slotState(@RequestBody SlotStateRequest req) {
        log.info("[POOL] slot_state slotId={} status={}", req.slotId(), req.status());
        // DRAINING: 业务侧不再下发新任务到该槽位
        return ApiResponse.ok(Map.of("ok", true));
    }

    /** 健康检查 — Java 端能否联通 Python 端 */
    @GetMapping("/health")
    public ApiResponse<Map<String, Object>> health() {
        return ApiResponse.ok(Map.of("status", "OK", "ts", System.currentTimeMillis()));
    }

    public record SlotDeadRequest(String slotId, Long userId, String reason) {}
    public record SlotStateRequest(String slotId, String status) {}
}
