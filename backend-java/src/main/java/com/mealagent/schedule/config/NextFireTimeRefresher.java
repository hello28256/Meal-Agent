package com.mealagent.schedule.config;

import com.mealagent.schedule.ScheduleJob;
import com.mealagent.schedule.ScheduleJobRepository;
import com.mealagent.schedule.ScheduleJobService;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import net.javacrumbs.shedlock.spring.annotation.SchedulerLock;
import org.quartz.Scheduler;
import org.quartz.Trigger;
import org.quartz.TriggerKey;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;

import java.time.LocalDateTime;
import java.time.ZoneId;
import java.util.List;

/**
 * 把 Quartz Trigger 实际算出来的 nextFireTime 写回 schedule_job.next_fire_time
 * 加速"我的定时"列表查询 (按 ADR 0005 §3)
 */
@Slf4j
@Component
@RequiredArgsConstructor
public class NextFireTimeRefresher {

    private final Scheduler quartzScheduler;
    private final ScheduleJobService jobService;
    private final ScheduleJobRepository jobRepository;

    @Scheduled(fixedDelayString = "${meal-agent.schedule.next-fire-refresh-seconds:30}000")
    @SchedulerLock(name = "next-fire-refresher", lockAtMostFor = "PT25S")
    public void refresh() {
        List<ScheduleJob> jobs = jobRepository.findAll();
        for (ScheduleJob job : jobs) {
            try {
                TriggerKey tk = TriggerKey.triggerKey(ScheduleJobService.triggerName(job.getId()),
                        ScheduleJobService.TRIGGER_GROUP);
                Trigger trigger = quartzScheduler.getTrigger(tk);
                if (trigger == null) continue;
                java.util.Date next = trigger.getNextFireTime();
                if (next == null) continue;
                LocalDateTime nextAt = LocalDateTime.ofInstant(
                        next.toInstant(), ZoneId.of("Asia/Shanghai"));
                jobRepository.updateNextFireTime(job.getId(), nextAt);
            } catch (Exception e) {
                log.debug("[NEXT-FIRE-REFRESH] skip jobId={} err={}", job.getId(), e.getMessage());
            }
        }
    }
}
