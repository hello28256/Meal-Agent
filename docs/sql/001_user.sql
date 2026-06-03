-- 001_user.sql
-- 阶段 3 用户系统 schema（按 ADR 0005 §1 + §7）
-- 包含：user / user_preference 两张表
-- 设计要点：
--   1. id 用自增 BIGINT（JPA 友好）
--   2. unionid 唯一索引（多端打通）
--   3. miniapp_openid / mp_openid / app_openid 三个唯一索引（每端一个 openid）
--   4. role 字段预留 ADMIN / USER / JOB
--   5. status 预留 BANNED 软删

CREATE DATABASE IF NOT EXISTS meal_agent DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
USE meal_agent;

-- ==========================================
-- 1. user 表
-- ==========================================
CREATE TABLE IF NOT EXISTS `user` (
  `id`              BIGINT        NOT NULL AUTO_INCREMENT,
  `unionid`         VARCHAR(64)   DEFAULT NULL,
  `miniapp_openid`  VARCHAR(64)   DEFAULT NULL,
  `mp_openid`       VARCHAR(64)   DEFAULT NULL,
  `app_openid`      VARCHAR(64)   DEFAULT NULL,
  `nickname`        VARCHAR(64)   DEFAULT NULL,
  `avatar_url`      VARCHAR(256)  DEFAULT NULL,
  `role`            VARCHAR(16)   NOT NULL DEFAULT 'USER',
  `status`          VARCHAR(16)   NOT NULL DEFAULT 'ACTIVE',
  `created_at`      DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `updated_at`      DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_user_unionid`        (`unionid`),
  UNIQUE KEY `uk_user_miniapp_openid` (`miniapp_openid`),
  UNIQUE KEY `uk_user_mp_openid`      (`mp_openid`),
  UNIQUE KEY `uk_user_app_openid`     (`app_openid`),
  KEY `idx_user_role`   (`role`),
  KEY `idx_user_status` (`status`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='用户表 - 阶段 3 多租户';

-- ==========================================
-- 2. user_preference 表
-- ==========================================
CREATE TABLE IF NOT EXISTS `user_preference` (
  `user_id`         BIGINT        NOT NULL,
  `budget_max`      DECIMAL(8,2)  DEFAULT NULL,
  `taste_tags`      JSON          DEFAULT NULL,
  `avoid_merchants` JSON          DEFAULT NULL,
  `delivery_addr`   VARCHAR(256)  DEFAULT NULL,
  `updated_at`      DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`user_id`),
  CONSTRAINT `fk_pref_user` FOREIGN KEY (`user_id`) REFERENCES `user` (`id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='用户偏好 - 口味/忌口/不吃的店';
