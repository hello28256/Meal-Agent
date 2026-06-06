-- Meal-Agent 阶段 4 计费模块 DDL
-- 004_billing.sql

USE meal_agent;

-- 1. 订阅表
CREATE TABLE IF NOT EXISTS subscription (
  id              BIGINT       PRIMARY KEY AUTO_INCREMENT,
  user_id         BIGINT       NOT NULL,
  plan            VARCHAR(16)  NOT NULL,         -- FREE/PRO/TEAM
  started_at      DATETIME     NOT NULL,
  expires_at      DATETIME     NOT NULL,
  source          VARCHAR(16)  NOT NULL,         -- CARD/PAY/TRIAL
  card_id         BIGINT,
  pay_order_id    BIGINT,
  created_at      DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
  KEY idx_user (user_id),
  KEY idx_expires (expires_at),
  KEY idx_pay_order (pay_order_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- 2. 卡密表
CREATE TABLE IF NOT EXISTS redeem_code (
  id              BIGINT       PRIMARY KEY AUTO_INCREMENT,
  code            VARCHAR(32)  UNIQUE NOT NULL,
  plan            VARCHAR(16)  NOT NULL,         -- PRO/TEAM
  duration_days   INT          NOT NULL,         -- 30/365
  status          VARCHAR(16)  NOT NULL DEFAULT 'UNUSED',  -- UNUSED/USED/EXPIRED
  used_by         BIGINT,
  used_at         DATETIME,
  created_at      DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
  KEY idx_status (status)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
