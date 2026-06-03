package com.mealagent.schedule;

import meal.MealResultOuterClass.MealResult;
import meal.MealResultOuterClass.ResultStatus;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.amqp.core.Message;
import org.springframework.amqp.rabbit.annotation.RabbitListener;
import org.springframework.stereotype.Component;

import java.time.LocalDateTime;

/**
 * 消费 meal.result 队列 (按 ADR 0005 §8)
 * <p>
 * Agent 端完成任务后, 把 MealResult Protobuf 发回 Java 端.
 * 本类负责把状态推进到 SUCCESS / FAILED 并触发:
 *  - max 失败 -> SubscriptionService 推订阅消息 (TODO: 后续实现)
 *  - 写 ScheduleInstance 状态
 */
@Slf4j
@Component
@RequiredArgsConstructor
public class TaskResultListener {

    private final ScheduleInstanceService instanceService;

    @RabbitListener(queues = "meal.result")
    public void onResult(byte[] body, Message rawMessage) {
        MealResult result;
        try {
            result = MealResult.parseFrom(body);
        } catch (Exception e) {
            log.error("[RESULT-LISTENER] parse error, bytes={}", body.length, e);
            return;
        }
        log.info("[RESULT-LISTENER] taskId={} userId={} status={} errorCode={}",
                result.getTaskId(), result.getUserId(), result.getStatus(), result.getErrorCode());

        // taskId = task-<jobId>-<fireEpochMs>  (见 TaskPublisher)
        Long jobId = extractJobId(result.getTaskId());
        Long userId = parseLong(result.getUserId());
        if (jobId == null || userId == null) {
            log.warn("[RESULT-LISTENER] skip, cannot parse ids taskId={}", result.getTaskId());
            return;
        }

        // 找到最新一条 instance (同一 jobId + userId + 未完成)
        // 这里简化: 直接 service.findLatestPendingAndAdvance
        if (result.getStatus() == ResultStatus.SUCCESS) {
            instanceService.markSuccess(jobId, userId, result.getOrderId(), result.getScreenshotUrl());
        } else {
            instanceService.markFailedAndScheduleRetry(
                    jobId, userId,
                    result.getErrorCode(),
                    result.getErrorMessage(),
                    LocalDateTime.now()
            );
        }
    }

    private static Long extractJobId(String taskId) {
        if (taskId == null) return null;
        // task-<jobId>-<ts>
        String[] parts = taskId.split("-");
        if (parts.length < 3) return null;
        try {
            return Long.parseLong(parts[1]);
        } catch (NumberFormatException e) {
            return null;
        }
    }

    private static Long parseLong(String s) {
        try {
            return s == null ? null : Long.parseLong(s);
        } catch (NumberFormatException e) {
            return null;
        }
    }
}
