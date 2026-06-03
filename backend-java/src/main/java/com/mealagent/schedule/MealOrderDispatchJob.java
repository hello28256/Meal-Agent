package com.mealagent.schedule;

import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import net.javacrumbs.shedlock.spring.annotation.SchedulerLock;
import org.quartz.JobExecutionContext;
import org.quartz.JobExecutionException;
import org.springframework.scheduling.quartz.QuartzJobBean;
import org.springframework.stereotype.Component;

import java.time.LocalDateTime;

/**
 * Quartz Job: 只做派发 (按 ADR 0005 §3 红线)
 * <pre>
 *   - Job 内禁止做 60s+ 重活 (VLM/ADB 都在 Agent 端)
 *   - 拿到用户级锁 -> 写 ScheduleInstance(TRIGGERED) -> 发 MQ -> 退出
 *   - 超时由 shedlock defaultLockAtMostFor=PT30S 兜底
 * </pre>
 */
@Slf4j
@Component
@RequiredArgsConstructor
public class MealOrderDispatchJob extends QuartzJobBean {

    private final UserLockService userLockService;
    private final TaskPublisher taskPublisher;
    private final ScheduleInstanceService instanceService;
    private final ScheduleJobService jobService;

    @Override
    @SchedulerLock(name = "meal-dispatch-job", lockAtMostFor = "PT30S", lockAtLeastFor = "PT1S")
    public void executeInternal(JobExecutionContext context) throws JobExecutionException {
        Long jobId = context.getMergedJobDataMap().getLong("jobId");
        Long userId = context.getMergedJobDataMap().getLong("userId");
        java.time.LocalDateTime fireTime = LocalDateTime.ofInstant(
                context.getFireTime().toInstant(),
                java.time.ZoneId.of("Asia/Shanghai"));

        log.info("[DISPATCH-JOB] fire jobId={} userId={} fireTime={}", jobId, userId, fireTime);

        // 1) 拿用户级串行锁 (红线 6: 同用户不能并发)
        Boolean dispatched = userLockService.tryWithLock(userId, 0, 60_000, () -> {
            try {
                // 2) 写 ScheduleInstance(PENDING -> TRIGGERED)
                ScheduleInstance inst = instanceService.createPending(jobId, userId, fireTime);
                instanceService.markTriggered(inst.getId(), userId);

                // 3) 发 MQ -> Agent
                taskPublisher.publishMealTask(jobId, userId, fireTime);
                return Boolean.TRUE;
            } catch (Exception e) {
                log.error("[DISPATCH-JOB] error jobId={} userId={}", jobId, userId, e);
                return Boolean.FALSE;
            }
        });

        if (dispatched == null) {
            log.warn("[DISPATCH-JOB] user lock not acquired, skip jobId={} userId={}", jobId, userId);
        } else {
            // 4) 写回 last_fire_time (用于运维)
            try {
                ScheduleJob job = jobService.get(userId, jobId);
                job.setLastFireTime(LocalDateTime.now());
            } catch (Exception e) {
                log.debug("[DISPATCH-JOB] last_fire_time update ignored: {}", e.getMessage());
            }
        }
    }
}
