-- Meal-Agent 阶段 3 订单管理 + 美团账号 Schema
-- 编号: 003 (续 001_user / 002_schedule 之后)
-- 决策依据: docs/adr/0005-multi-tenant.md §5 (订单) + §7 (meituan_account)
-- 红线约束:
--   3. 多租户严格隔离: order.user_id 必有索引, 所有查询必须带 user_id
--   5. 不持久化美团密码: meituan_account.cookie_blob 必须 AES-GCM 加密
--   1. Agent 永远不代付: 订单状态机 PAID 由微信支付回调推进, 业务侧不直写

CREATE TABLE IF NOT EXISTS `order` (
  id              BIGINT         PRIMARY KEY AUTO_INCREMENT,
  user_id         BIGINT         NOT NULL                            COMMENT '所属用户 (红线 3 强校验)',
  merchant_id     VARCHAR(64)    NOT NULL                            COMMENT '美团商家 ID',
  merchant_name   VARCHAR(128)                                       COMMENT '商家名 (冗余, 列表展示)',
  items_json      JSON            NOT NULL                           COMMENT '菜品明细 [{sku, name, qty, price}]',
  total_amount    DECIMAL(8,2)                                       COMMENT '订单总金额 (元, 加购后回填)',
  status          VARCHAR(16)     NOT NULL                            COMMENT 'PENDING/ADDED_TO_CART/CONFIRMED/PAID/COMPLETED/FAILED/EXPIRED',
  screenshot_url  VARCHAR(256)                                       COMMENT '加购成功截图 (CDN URL)',
  wx_prepay_id    VARCHAR(64)                                        COMMENT '微信预支付单 ID (微信支付回调后回填)',
  wx_transaction_id VARCHAR(64)                                      COMMENT '微信支付交易单号 (PAID 后回填, 对账用)',
  expire_at       DATETIME                                           COMMENT '订单过期时间 (默认 created_at + 30min)',
  created_at      DATETIME         NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at      DATETIME         NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  -- 多租户隔离核心索引 (红线 3)
  KEY idx_user_status (user_id, status),
  KEY idx_user_created (user_id, created_at),
  -- EXPIRED 扫描任务: 找 30 分钟未支付订单
  KEY idx_status_expire (status, expire_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='订单表 (状态机驱动, 详见 ADR 0005 §5)';

CREATE TABLE IF NOT EXISTS meituan_account (
  user_id         BIGINT          PRIMARY KEY                        COMMENT '一个用户一个美团账号 (per-user 独占)',
  cookie_blob    VARBINARY(2048)  NOT NULL                           COMMENT 'AES-GCM 加密的 cookie 串 (红线 5)',
  expires_at      DATETIME                                           COMMENT 'cookie 失效时间',
  last_login_at   DATETIME                                           COMMENT '上次扫码登录时间',
  last_refresh_at DATETIME                                           COMMENT '上次 cookie 续期时间',
  status          VARCHAR(16)     NOT NULL DEFAULT 'ACTIVE'         COMMENT 'ACTIVE/EXPIRED/INVALID',
  created_at      DATETIME         NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at      DATETIME         NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  KEY idx_status_expires (status, expires_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='美团账号 (per-user 独占, 加密 cookie)';
