package com.mealagent.schedule;

import jakarta.persistence.LockModeType;
import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.data.jpa.repository.Lock;
import org.springframework.data.jpa.repository.Query;
import org.springframework.data.repository.query.Param;
import org.springframework.stereotype.Repository;

import java.time.LocalDateTime;
import java.util.List;
import java.util.Optional;

@Repository
public interface ScheduleInstanceRepository extends JpaRepository<ScheduleInstance, Long> {

    /** 多租户: 永远带 userId 过滤 */
    Optional<ScheduleInstance> findByIdAndUserId(Long id, Long userId);

    List<ScheduleInstance> findByJobIdOrderByFireTimeDesc(Long jobId);

    List<ScheduleInstance> findByUserIdAndStatusOrderByFireTimeDesc(Long userId, String status);

    /**
     * SELECT ... FOR UPDATE 悲观锁 (按 ADR 0005 §3 "状态推进")
     * <p>
     * 用于: PENDING -> TRIGGERED / FAILED -> RETRY_WAIT / RETRY_WAIT -> RUNNING 等
     * 任何"读 -> 改 -> 写"的状态推进路径, 必须在事务内调用此方法
     */
    @Lock(LockModeType.PESSIMISTIC_WRITE)
    @Query("SELECT s FROM ScheduleInstance s WHERE s.id = :id AND s.userId = :userId")
    Optional<ScheduleInstance> lockByIdAndUserId(@Param("id") Long id, @Param("userId") Long userId);

    /**
     * 到期需要重试的实例 (RETRY_WAIT 子态 + next_retry_at 已过)
     * ShedLock 30s 周期扫表
     */
    @Query("SELECT s FROM ScheduleInstance s WHERE s.status = 'RETRY_WAIT' AND s.nextRetryAt <= :now")
    List<ScheduleInstance> findDueRetries(@Param("now") LocalDateTime now);
}
