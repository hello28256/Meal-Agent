package com.mealagent.schedule;

import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.data.jpa.repository.Modifying;
import org.springframework.data.jpa.repository.Query;
import org.springframework.data.repository.query.Param;
import org.springframework.stereotype.Repository;

import java.time.LocalDateTime;
import java.util.List;
import java.util.Optional;

@Repository
public interface ScheduleJobRepository extends JpaRepository<ScheduleJob, Long> {

    /** 多租户: 永远带 userId 过滤 */
    Optional<ScheduleJob> findByIdAndUserId(Long id, Long userId);

    List<ScheduleJob> findByUserIdOrderByCreatedAtDesc(Long userId);

    /**
     * 写回 next_fire_time 冗余列 (按 ADR 0005 §3, 30s 周期)
     * 原生 SQL 避免 @Version 乐观锁冲突
     */
    @Modifying
    @Query(value = "UPDATE schedule_job SET next_fire_time = :nextAt WHERE id = :id",
            nativeQuery = true)
    int updateNextFireTime(@Param("id") Long id, @Param("nextAt") LocalDateTime nextAt);
}
