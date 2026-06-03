package com.mealagent.schedule;

import jakarta.persistence.*;
import lombok.Data;
import lombok.NoArgsConstructor;

import java.time.LocalDateTime;

/**
 * 每次执行实例 + 6 态状态机 (按 ADR 0005 §3)
 * <pre>
 *   PENDING -> TRIGGERED -> RUNNING -> SUCCESS
 *                              |
 *                              +-> FAILED -> RETRY_WAIT -> RUNNING  (指数退避 60/300/1500s)
 *                              |
 *                              +-> PAUSED  (用户主动暂停)
 * </pre>
 * <p>
 * 状态推进使用 SELECT ... FOR UPDATE 悲观锁 (见 ScheduleInstanceService#lockById)
 */
@Data
@NoArgsConstructor
@Entity
@Table(name = "schedule_instance")
public class ScheduleInstance {

    /** 状态枚举 (与 DB status 字段一一对应) */
    public static final String STATUS_PENDING = "PENDING";
    public static final String STATUS_TRIGGERED = "TRIGGERED";
    public static final String STATUS_RUNNING = "RUNNING";
    public static final String STATUS_SUCCESS = "SUCCESS";
    public static final String STATUS_FAILED = "FAILED";
    public static final String STATUS_PAUSED = "PAUSED";
    /** 子态: 等待重试中 (F -> RETRY_WAIT -> R), 通过 retry_count &gt; 0 区分 */
    public static final String STATUS_RETRY_WAIT = "RETRY_WAIT";

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(name = "job_id", nullable = false)
    private Long jobId;

    /** 多租户隔离: 冗余存储, 列表查询不用 JOIN (按 ADR 0005 §4) */
    @Column(name = "user_id", nullable = false)
    private Long userId;

    @Column(name = "fire_time", nullable = false)
    private LocalDateTime fireTime;

    @Column(nullable = false, length = 16)
    private String status = STATUS_PENDING;

    @Column(name = "retry_count", nullable = false)
    private Integer retryCount = 0;

    /** RETRY_WAIT 子态: 下次重试时间 */
    @Column(name = "next_retry_at")
    private LocalDateTime nextRetryAt;

    @Column(name = "error_code", length = 32)
    private String errorCode;

    @Column(name = "error_message", length = 512)
    private String errorMessage;

    @Column(name = "started_at")
    private LocalDateTime startedAt;

    @Column(name = "finished_at")
    private LocalDateTime finishedAt;

    /** max 失败后是否已推订阅消息 (防重复推送) */
    @Column(name = "notify_sent", nullable = false)
    private Boolean notifySent = Boolean.FALSE;

    @Column(name = "created_at", insertable = false, updatable = false)
    private LocalDateTime createdAt;

    @Column(name = "updated_at", insertable = false, updatable = false)
    private LocalDateTime updatedAt;
}
