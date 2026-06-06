-- Meal-Agent 阶段 4 风控 + 审计 SQL
-- 按 ADR 0006 §4 (风控) / §6 (审计) 实装

-- 1. account_health 账号健康度
--    主键 = user_id（一对一）
--    输入: 最近 7 天异常 / 验证码 / 登录失败 / 加购成功
--    输出: HEALTHY / RISKY / CRITICAL
CREATE TABLE IF NOT EXISTS account_health (
  user_id         BIGINT       PRIMARY KEY,
  health          VARCHAR(16)  NOT NULL DEFAULT 'HEALTHY',
  anomaly_7d      INT          NOT NULL DEFAULT 0,
  captcha_7d      INT          NOT NULL DEFAULT 0,
  login_fail_7d   INT          NOT NULL DEFAULT 0,
  cart_success_7d INT          NOT NULL DEFAULT 0,
  cooldown_until  DATETIME,
  updated_at      DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='账号健康度（红线 3 多租户: 每用户一行）';

-- 2. audit_log 审计日志（DSL 数据安全法合规）
--    谁在什么时候访问了哪个 user_id 的敏感数据
CREATE TABLE IF NOT EXISTS audit_log (
  id              BIGINT       PRIMARY KEY AUTO_INCREMENT,
  actor_id        BIGINT       NOT NULL,
  action          VARCHAR(64)  NOT NULL,
  target_user_id  BIGINT,
  ip              VARCHAR(64),
  user_agent      VARCHAR(256),
  created_at      DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
  KEY idx_target (target_user_id),
  KEY idx_actor (actor_id),
  KEY idx_action_time (action, created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='审计日志（红线 3 合规）';
