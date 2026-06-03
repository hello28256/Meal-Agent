package com.mealagent.pool;

import com.mealagent.common.ApiResponse;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpEntity;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpMethod;
import org.springframework.http.MediaType;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClientException;
import org.springframework.web.client.RestTemplate;

import java.util.Map;

/**
 * 模拟器池管理端 (Python FastAPI) HTTP 客户端。
 * 端点契约 (Python 端在 agent-python/src/meal_agent/pool/routes.py):
 * <ul>
 *   <li>POST /api/v1/pool/acquire   { userId, taskType } → { slotId, slotStatus }</li>
 *   <li>POST /api/v1/pool/release   { slotId }           → { ok: true }</li>
 *   <li>POST /api/v1/pool/heartbeat { slotId }           → { slotStatus, ttl }</li>
 * </ul>
 */
@Slf4j
@Component
@RequiredArgsConstructor
public class PoolClientHttp {

    private final RestTemplate poolRestTemplate;

    @Value("${pool.base-url:http://localhost:8000}")
    private String baseUrl;

    /**
     * 申请一个模拟器槽位 (per-user 独占)。
     * @return slotId, 失败时返回 null
     */
    public String acquireSlot(Long userId, String taskType) {
        String url = baseUrl + "/api/v1/pool/acquire";
        try {
            Map<String, Object> resp = poolRestTemplate.exchange(
                    url, HttpMethod.POST,
                    jsonEntity(Map.of("userId", userId, "taskType", taskType)),
                    Map.class
            ).getBody();
            if (resp == null) {
                log.warn("[POOL] acquire null response userId={}", userId);
                return null;
            }
            Object slotId = resp.get("slotId");
            if (slotId == null) {
                log.info("[POOL] acquire no slot userId={} resp={}", userId, resp);
                return null;
            }
            log.info("[POOL] acquire ok userId={} slotId={}", userId, slotId);
            return slotId.toString();
        } catch (RestClientException e) {
            log.error("[POOL] acquire failed userId={} reason={}", userId, e.getMessage());
            return null;
        }
    }

    /** 释放槽位 (任务结束 / 失败 / 用户主动取消) */
    public boolean releaseSlot(String slotId) {
        String url = baseUrl + "/api/v1/pool/release";
        try {
            Map<String, Object> resp = poolRestTemplate.exchange(
                    url, HttpMethod.POST,
                    jsonEntity(Map.of("slotId", slotId)),
                    Map.class
            ).getBody();
            boolean ok = resp != null && Boolean.TRUE.equals(resp.get("ok"));
            log.info("[POOL] release slotId={} ok={}", slotId, ok);
            return ok;
        } catch (RestClientException e) {
            log.error("[POOL] release failed slotId={} reason={}", slotId, e.getMessage());
            return false;
        }
    }

    /**
     * 心跳续约 (Agent 5s 一次, Pool 端 30s 失联判死)。
     * @return 槽位状态 (WARM/ASSIGNED/BUSY/DRAINING/DEAD) + 剩余 TTL 秒
     */
    public HeartbeatResult heartbeat(String slotId) {
        String url = baseUrl + "/api/v1/pool/heartbeat";
        try {
            Map<String, Object> resp = poolRestTemplate.exchange(
                    url, HttpMethod.POST,
                    jsonEntity(Map.of("slotId", slotId)),
                    Map.class
            ).getBody();
            if (resp == null) {
                return HeartbeatResult.dead();
            }
            String status = String.valueOf(resp.getOrDefault("slotStatus", "DEAD"));
            long ttl = ((Number) resp.getOrDefault("ttl", 0)).longValue();
            return new HeartbeatResult(status, ttl);
        } catch (RestClientException e) {
            log.warn("[POOL] heartbeat failed slotId={} reason={}", slotId, e.getMessage());
            return HeartbeatResult.dead();
        }
    }

    private HttpEntity<Map<String, Object>> jsonEntity(Map<String, Object> body) {
        HttpHeaders h = new HttpHeaders();
        h.setContentType(MediaType.APPLICATION_JSON);
        // 内部调用, 不带用户 JWT; Pool 端只校验服务内部 token (后续可加)
        h.set("X-Internal-Caller", "backend-java");
        return new HttpEntity<>(body, h);
    }

    /** 心跳返回值封装 */
    public record HeartbeatResult(String slotStatus, long ttl) {
        public boolean isDead() {
            return "DEAD".equals(slotStatus) || slotStatus == null;
        }
        public static HeartbeatResult dead() {
            return new HeartbeatResult("DEAD", 0);
        }
    }
}
