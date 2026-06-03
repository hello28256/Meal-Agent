package com.mealagent.schedule;

import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.quartz.*;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.time.LocalDateTime;
import java.time.ZoneId;
import java.util.List;
import java.util.TimeZone;

/**
 * ScheduleJob CRUD + 动态 Quartz Trigger 注册 (按 ADR 0005 §3)
 * <p>
 *  - create / update / delete 都同步操作 Quartz Scheduler
 *  - Trigger jobName = "job_<id>", group = "schedule"
 *  - Misfire 策略: withMisfireHandlingInstructionDoNothing (节点宕机后丢弃过期任务)
 */
@Slf4j
@Service
@RequiredArgsConstructor
public class ScheduleJobService {

    public static final String JOB_GROUP = "schedule";
    public static final String TRIGGER_GROUP = "schedule";

    private final ScheduleJobRepository jobRepository;
    private final Scheduler quartzScheduler;

    @Transactional
    public ScheduleJob create(Long userId, String name, String cronExpr, String mealType) {
        ScheduleJob job = new ScheduleJob();
        job.setUserId(userId);
        job.setName(name);
        job.setCronExpr(cronExpr);
        job.setMealType(mealType == null ? "LUNCH" : mealType);
        job.setEnabled(Boolean.TRUE);
        job = jobRepository.save(job);
        registerQuartzTrigger(job);
        return job;
    }

    @Transactional
    public ScheduleJob update(Long userId, Long jobId, String name, String cronExpr, Boolean enabled) {
        ScheduleJob job = jobRepository.findByIdAndUserId(jobId, userId)
                .orElseThrow(() -> new IllegalArgumentException("schedule job not found: " + jobId));
        if (name != null) job.setName(name);
        if (cronExpr != null) job.setCronExpr(cronExpr);
        if (enabled != null) job.setEnabled(enabled);
        job = jobRepository.save(job);
        // 重新注册 (cron 改了就重建 Trigger)
        unregisterQuartzTrigger(jobId);
        if (Boolean.TRUE.equals(job.getEnabled())) {
            registerQuartzTrigger(job);
        }
        return job;
    }

    @Transactional
    public void delete(Long userId, Long jobId) {
        ScheduleJob job = jobRepository.findByIdAndUserId(jobId, userId)
                .orElseThrow(() -> new IllegalArgumentException("schedule job not found: " + jobId));
        unregisterQuartzTrigger(jobId);
        jobRepository.delete(job);
    }

    public ScheduleJob get(Long userId, Long jobId) {
        return jobRepository.findByIdAndUserId(jobId, userId)
                .orElseThrow(() -> new IllegalArgumentException("schedule job not found: " + jobId));
    }

    public List<ScheduleJob> listByUser(Long userId) {
        return jobRepository.findByUserIdOrderByCreatedAtDesc(userId);
    }

    // ---------- Quartz 集成 ----------

    private void registerQuartzTrigger(ScheduleJob job) {
        try {
            JobKey jobKey = JobKey.jobKey(jobName(job.getId()), JOB_GROUP);
            JobDetail detail = JobBuilder.newJob(MealOrderDispatchJob.class)
                    .withIdentity(jobKey)
                    .storeDurably()
                    .usingJobData("userId", job.getUserId())
                    .usingJobData("jobId", job.getId())
                    .build();

            CronTrigger trigger = TriggerBuilder.newTrigger()
                    .withIdentity(triggerName(job.getId()), TRIGGER_GROUP)
                    .forJob(jobKey)
                    .withSchedule(CronScheduleBuilder
                            .cronSchedule(job.getCronExpr())
                            .inTimeZone(TimeZone.getTimeZone(ZoneId.of("Asia/Shanghai")))
                            .withMisfireHandlingInstructionDoNothing())
                    .build();

            // 已存在则替换
            if (quartzScheduler.checkExists(jobKey)) {
                quartzScheduler.deleteJob(jobKey);
            }
            quartzScheduler.scheduleJob(detail, trigger);
            log.info("[QUARTZ] registered jobId={} cron={}", job.getId(), job.getCronExpr());
        } catch (SchedulerException e) {
            log.error("[QUARTZ] register failed jobId={}", job.getId(), e);
            throw new RuntimeException("quartz register failed", e);
        }
    }

    private void unregisterQuartzTrigger(Long jobId) {
        try {
            JobKey jobKey = JobKey.jobKey(jobName(jobId), JOB_GROUP);
            if (quartzScheduler.checkExists(jobKey)) {
                quartzScheduler.deleteJob(jobKey);
                log.info("[QUARTZ] unregistered jobId={}", jobId);
            }
        } catch (SchedulerException e) {
            log.error("[QUARTZ] unregister failed jobId={}", jobId, e);
        }
    }

    public static String jobName(Long jobId) {
        return "job_" + jobId;
    }

    public static String triggerName(Long jobId) {
        return "trigger_" + jobId;
    }
}
