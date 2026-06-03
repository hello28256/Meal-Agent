package com.mealagent.schedule;

import jakarta.persistence.*;
import lombok.Data;
import lombok.NoArgsConstructor;

import java.time.LocalDateTime;

/**
 * 定时任务定义 (按 ADR 0005 §3)
 * <p>
 *  - 一行 = 用户设置的一条"定时点餐"配置 (cron)
 *  - Quartz 通过 jobName="job_<id>" 关联
 *  - next_fire_time 冗余列每 30s 写回一次 (加速列表查询)
 */
@Data
@NoArgsConstructor
@Entity
@Table(name = "schedule_job")
public class ScheduleJob {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    /** 多租户隔离: 任务属于哪个用户 (按 ADR 0005 §4) */
    @Column(name = "user_id", nullable = false)
    private Long userId;

    @Column(nullable = false, length = 64)
    private String name;

    /** 标准 7 段 cron, 强制 Asia/Shanghai */
    @Column(name = "cron_expr", nullable = false, length = 64)
    private String cronExpr;

    /** LUNCH / DINNER */
    @Column(name = "meal_type", nullable = false, length = 16)
    private String mealType = "LUNCH";

    /** 用户 PAUSED 时改 false, 同时 Quartz Trigger 也 pause */
    @Column(nullable = false)
    private Boolean enabled = Boolean.TRUE;

    /** 冗余列: 下次触发时间 (ShedLock 30s 周期任务写回) */
    @Column(name = "next_fire_time")
    private LocalDateTime nextFireTime;

    @Column(name = "last_fire_time")
    private LocalDateTime lastFireTime;

    /** 乐观锁: Quartz 触发时 +1, 避免和 ScheduleInstanceService 并发写冲突 */
    @Version
    @Column(nullable = false)
    private Integer version = 0;

    @Column(name = "created_at", insertable = false, updatable = false)
    private LocalDateTime createdAt;

    @Column(name = "updated_at", insertable = false, updatable = false)
    private LocalDateTime updatedAt;
}
