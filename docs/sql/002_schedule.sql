-- 阶段 3 调度系统表 schema (按 ADR 0005 §3)
-- 用法:docker exec -i mysql mysql -uroot -p meal_agent < docs/sql/002_schedule.sql

-- ============================================================
-- 1. schedule_job: 定时任务定义(cron)
-- ============================================================
CREATE TABLE IF NOT EXISTS schedule_job (
  id              BIGINT       PRIMARY KEY AUTO_INCREMENT,
  user_id         BIGINT       NOT NULL                    COMMENT '多租户隔离: 任务属于哪个用户',
  name            VARCHAR(64)  NOT NULL                    COMMENT '任务名(用户起的别名, 如"周三中午")',
  cron_expr       VARCHAR(64)  NOT NULL                    COMMENT '标准 7 段 cron, 强制 Asia/Shanghai',
  meal_type       VARCHAR(16)  NOT NULL DEFAULT 'LUNCH'    COMMENT 'LUNCH/DINNER',
  enabled         TINYINT(1)   NOT NULL DEFAULT 1          COMMENT '是否启用, 用户 PAUSED 时改 0',
  next_fire_time  DATETIME     NULL                        COMMENT '冗余列: 下次触发时间(每 30s 由 ShedLock 任务写回, 加速列表查询)',
  last_fire_time  DATETIME     NULL                        COMMENT '上次实际触发时间',
  version         INT          NOT NULL DEFAULT 0          COMMENT '乐观锁: Quartz 触发时 +1',
  created_at      DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at      DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  KEY idx_user_enabled (user_id, enabled),
  KEY idx_next_fire (next_fire_time)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
  COMMENT='定时任务定义; Quartz 通过 job_name=job_<id> 关联';

-- ============================================================
-- 2. schedule_instance: 每次执行实例 + 6 态状态机
-- 状态机(按 ADR 0005 §3):
--   PENDING -> TRIGGERED -> RUNNING -> SUCCESS
--                            |
--                            +-> FAILED -> RETRY_WAIT -> RUNNING  (指数退避 60/300/1500s)
--                            |
--                            +-> PAUSED  (用户主动暂停)
-- ============================================================
CREATE TABLE IF NOT EXISTS schedule_instance (
  id              BIGINT       PRIMARY KEY AUTO_INCREMENT,
  job_id          BIGINT       NOT NULL                    COMMENT '关联 schedule_job.id',
  user_id         BIGINT       NOT NULL                    COMMENT '多租户隔离: 冗余存储, 列表查询不用 JOIN',
  fire_time       DATETIME     NOT NULL                    COMMENT '计划触发时间',
  status          VARCHAR(16)  NOT NULL DEFAULT 'PENDING'  COMMENT 'PENDING/TRIGGERED/RUNNING/SUCCESS/FAILED/PAUSED/RETRY_WAIT',
  retry_count     INT          NOT NULL DEFAULT 0          COMMENT '已重试次数(0-3)',
  next_retry_at   DATETIME     NULL                        COMMENT 'RETRY_WAIT 子态: 下次重试时间',
  error_code      VARCHAR(32)  NULL                        COMMENT '最后一次错误码',
  error_message   VARCHAR(512) NULL                        COMMENT '最后一次错误描述',
  started_at      DATETIME     NULL,
  finished_at     DATETIME     NULL,
  notify_sent     TINYINT(1)   NOT NULL DEFAULT 0          COMMENT 'max 失败后是否已推订阅消息(防重复推送)',
  created_at      DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at      DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  KEY idx_job_fire (job_id, fire_time),
  KEY idx_user_status (user_id, status),
  KEY idx_status_retry (status, next_retry_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
  COMMENT='每次执行实例; SELECT ... FOR UPDATE 悲观锁推进状态';

-- ============================================================
-- 3. shedlock 表(ShedLock 官方表, 与 Quartz 同库)
-- ============================================================
CREATE TABLE IF NOT EXISTS shedlock (
  name       VARCHAR(64)  NOT NULL PRIMARY KEY,
  lock_until DATETIME     NOT NULL,
  locked_at  DATETIME     NOT NULL,
  locked_by  VARCHAR(255) NOT NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
  COMMENT='ShedLock 锁表(独立 schema 也可, 本项目同库简化)';

-- ============================================================
-- 4. Quartz 12 张表 (Spring Boot 自动建, 这里给出 DDL 摘要)
-- Spring Boot spring.quartz.job-store-type=jdbc 启动时会自动
-- 执行 schema 初始化 (isClustered=true 需要先建表).
-- 完整 DDL 见: https://github.com/quartz-scheduler/quartz/blob/main/quartz/src/main/resources/org/quartz/impl/jdbcjobstore/tables_xxx.sql
-- 表 schema: quartz (与业务表隔离)
-- ============================================================
-- QRTZ_CALENDARS
-- QRTZ_CRON_TRIGGERS
-- QRTZ_FIRED_TRIGGERS
-- QRTZ_JOB_DETAILS
-- QRTZ_LOCKS
-- QRTZ_PAUSED_TRIGGER_GRPS
-- QRTZ_SCHEDULER_STATE
-- QRTZ_SIMPLE_TRIGGERS
-- QRTZ_SIMPROP_TRIGGERS
-- QRTZ_TRIGGERS
-- QRTZ_BLOB_TRIGGERS
-- QRTZ_LOG (如使用 DatabaseLogging)
