package com.mealagent.api;

import com.mealagent.common.ApiResponse;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import java.time.Instant;
import java.util.Map;

/**
 * 健康检查端点。供 admin-vue 状态页 + Agent 启动时确认 Java 服务存活。
 */
@RestController
@RequestMapping("/api/v1")
public class HealthController {

    @GetMapping("/health")
    public ApiResponse<Map<String, Object>> health() {
        return ApiResponse.ok(Map.of(
                "service", "backend-java",
                "version", "0.1.0",
                "status", "UP",
                "timestamp", Instant.now().toString()
        ));
    }
}
