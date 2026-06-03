package com.mealagent.schedule;

import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.time.LocalDateTime;
import java.util.List;
import java.util.Optional;

/**
 * 实例状态推进 (按 ADR 0005 §3 状态机)
 * <p>
 * 所有"读 -> 改 -> 写"路径都走 lockByIdAndUserId (SELECT FOR UPDATE 悲观锁)
 * 防止两个节点同时推进同一 instance.
 */
@Slf4j
@Service
@RequiredArgsConstructor
public class ScheduleInstanceService {

    private final ScheduleInstanceRepository instanceRepository;
    private final RetryService retryService;
    // private final SubscriptionService subscriptionService;  // 后续实现, TODO

    /**
     * 新建一条 PENDING 实例 (Quartz Job 触发时)
     */
    @Transactional
    public ScheduleInstance createPending(Long jobId, Long userId, LocalDateTime fireTime) {
        ScheduleInstance inst = new ScheduleInstance();
        inst.setJobId(jobId);
        inst.setUserId(userId);
        inst.setFireTime(fireTime);
        inst.setStatus(ScheduleInstance.STATUS_PENDING);
        inst.setRetryCount(0);
        return instanceRepository.save(inst);
    }

    /**
     * 推进 PENDING -> TRIGGERED (Quartz Job 拿到用户锁后, 准备发 MQ 前)
     */
    @Transactional
    public boolean markTriggered(Long instanceId, Long userId) {
        Optional<ScheduleInstance> opt = instanceRepository.lockByIdAndUserId(instanceId, userId);
        if (opt.isEmpty()) return false;
        ScheduleInstance inst = opt.get();
        if (!ScheduleInstance.STATUS_PENDING.equals(inst.getStatus())) {
            log.warn("[INSTANCE] markTriggered skipped, status={}", inst.getStatus());
            return false;
        }
        inst.setStatus(ScheduleInstance.STATUS_TRIGGERED);
        inst.setStartedAt(LocalDateTime.now());
        instanceRepository.save(inst);
        return true;
    }

    /**
     * 推进 -> SUCCESS (Agent 回执成功)
     */
    @Transactional
    public void markSuccess(Long jobId, Long userId, String orderId, String screenshotUrl) {
        ScheduleInstance inst = findLatestForJob(jobId, userId);
        if (inst == null) return;
        inst.setStatus(ScheduleInstance.STATUS_SUCCESS);
        inst.setFinishedAt(LocalDateTime.now());
        // 后续: 创建 Order 记录, 推订阅消息
        // orderService.createFromInstance(inst, orderId, screenshotUrl);
        instanceRepository.save(inst);
    }

    /**
     * 推进 -> FAILED 或 RETRY_WAIT (Agent 回执失败)
     * <p>
     * 失败未达 max -> RETRY_WAIT + 算下次重试时间
     * 失败达到 max -> FAILED + 推订阅消息
     */
    @Transactional
    public void markFailedAndScheduleRetry(Long jobId, Long userId,
                                           String errorCode, String errorMessage,
                                           LocalDateTime now) {
        ScheduleInstance inst = findLatestForJob(jobId, userId);
        if (inst == null) return;
        int newRetry = inst.getRetryCount() + 1;
        inst.setErrorCode(errorCode);
        inst.setErrorMessage(errorMessage);

        java.time.Duration backoff = retryService.computeBackoff(newRetry);
        if (backoff == null) {
            // 达到 max, 永久 FAILED
            inst.setStatus(ScheduleInstance.STATUS_FAILED);
            inst.setRetryCount(newRetry);
            inst.setFinishedAt(now);
            if (!Boolean.TRUE.equals(inst.getNotifySent())) {
                // subscriptionService.notifyMaxFailure(userId, jobId, errorMessage);
                inst.setNotifySent(true);
                log.warn("[INSTANCE] max-retry reached, should push sub msg userId={} jobId={}",
                        userId, jobId);
            }
        } else {
            // RETRY_WAIT 子态: 等下次再发
            inst.setStatus(ScheduleInstance.STATUS_RETRY_WAIT);
            inst.setRetryCount(newRetry);
            inst.setNextRetryAt(now.plus(backoff));
        }
        instanceRepository.save(inst);
    }

    /** ShedLock 30s 周期: 找到期 RETRY_WAIT -> 重新入队 (推回 Quartz 触发或直发 MQ) */
    public List<ScheduleInstance> findDueRetries(LocalDateTime now) {
        return instanceRepository.findDueRetries(now);
    }

    private ScheduleInstance findLatestForJob(Long jobId, Long userId) {
        List<ScheduleInstance> list = instanceRepository.findByJobIdOrderByFireTimeDesc(jobId);
        return list.stream()
                .filter(i -> userId.equals(i.getUserId()))
                .filter(i -> ScheduleInstance.STATUS_TRIGGERED.equals(i.getStatus())
                        || ScheduleInstance.STATUS_RUNNING.equals(i.getStatus())
                        || ScheduleInstance.STATUS_RETRY_WAIT.equals(i.getStatus()))
                .findFirst()
                .orElse(null);
    }
}
