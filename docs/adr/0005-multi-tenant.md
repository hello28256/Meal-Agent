# ADR 0005：阶段 3 多租户架构设计

> 状态：已采纳 · 2026-06-03 · 阶段 3 决策（基于 3.1 三路调研）

## 背景

阶段 2 落地了单租户的 Agent 能力（VLM + 拟人化 + 异常自愈）。阶段 3 目标：把单租户系统升级为可对外服务的多租户 SaaS。

阶段 3 必须解决 4 个核心问题：
1. **谁在用** — 用户身份、登录、鉴权（跨端 JWT）
2. **谁的美团账号** — 多账号 cookie 隔离 + 加密存储
3. **什么时候点** — 定时调度系统（Quartz + ShedLock + MQ）
4. **多设备怎么管** — Android 模拟器池（K8s + per-user 独占 + 弹性伸缩）

详见 3.1 三路调研（WeChat / Pool / Scheduler 三份 RESEARCH 报告）。

## 决策

### 1. 用户系统

- **登录方式**：
  - 主：微信小程序 `wx.login()` → code → 后端 `code2session` → 自定义 JWT
  - 辅：账号密码（Vue 后台管理员）
- **JWT 库**：`io.jsonwebtoken:jjwt 0.12.6`（API 已升级为 `verifyWith` / `parseSignedClaims`）
- **双 Token**：
  - Access Token：2 小时，含 `userId` / `role` / `clientType` / `jti`
  - Refresh Token：30 天，**一次性 + 旋转**（每次 refresh 旧 jti 进 Redis 黑名单）
- **跨端共享**：claims 加 `clientType=MP|WEB|JOB`，所有端共用同一份 userId 主键
- **Spring Security 6**：用 `SecurityFilterChain` Bean（不再用 `WebSecurityConfigurerAdapter`），自定义 `OncePerRequestFilter` 解析 `Authorization: Bearer`
- **user 表主键策略**：`unionid` 为主键（多端打通），`openid` / `mp_openid` / `app_openid` 三个字段做唯一索引
- **角色**：`USER`（普通用户）/ `ADMIN`（运营）/ `JOB`（Agent 内部服务账号）

### 2. 模拟器池

- **架构选型**：K8s + per-user 独占 Pod + HPA 弹性伸缩
- **为什么 per-user 独占**：
  - 美团通过 `device_id` / `IMEI` / 微信 device profile 关联账号
  - 共享设备 = 100 用户关联 = 100 倍风控触发率
  - per-user 是底线，不妥协
- **镜像选型**：redroid（容器化 Android，~200MB，无 GMS）
  - 不带 Google 服务 → 风控特征少
  - 镜像固定（不拉 latest）→ 避免 device_id 漂移触发"新设备登录"
- **Cookie 加密**：
  - 加密算法：AES-GCM + HKDF
  - Master Key 从 KMS 读取（K8s Secret → env）
  - Per-user Key = HKDF(MasterKey, salt, userId)
  - Nonce 12B 随机，密文 + userId 作为 AAD 防重放
- **池管理器**：
  - FastAPI + Redis 分布式锁 + RabbitMQ
  - 槽位状态机：WARM → ASSIGNED → BUSY → DRAINING → DEAD
  - 复用已有 user 优先分配；LRU 选 WARM
  - 心跳 5s / 30s 失联判死
  - 闲置 30 分钟回收
- **HPA**：空闲 Pod 数 < 3 时自动扩容，扩到 80 上限
- **失败转移**：
  - 任务执行中 Pod 挂掉 → 状态机快照存 Redis
  - MQ 重新入队 → 新 Pod 从断点续跑（不从头来）
  - 通知 Java `pool/slot_dead` 触发上层告警

### 3. 调度系统

- **三层架构**（各司其职，不混用职责）：
  - **Quartz 集群**：`JobStoreTX` + `isClustered=true` → 解决"同一定时多节点重复触发"
  - **ShedLock**（Redis 提供方）→ Job 内部"用户级串行锁"
  - **RabbitMQ 用户队列**（ADR 0003）→ 任务下发到 Agent
- **状态机 6 态 + 子态**：
  ```
  PENDING → TRIGGERED → RUNNING → SUCCESS
                              ↓
                          FAILED → RETRY_WAIT → RUNNING
                              ↓
                          PAUSED（用户主动暂停）
  ```
- **重试策略**：指数退避 60s → 300s → 1500s，max 3 次，±20% 抖动
- **失败通知**：max 失败后一次性推订阅消息；同一天所有失败合并一条
- **MySQL schema**：
  - `schedule_job`（cron 定义 + next_fire_time 冗余列）
  - `schedule_instance`（每次执行实例 + 状态机）
  - `shedlock`（锁表，独立 schema）
  - Quartz 12 张表（独立 schema `quartz`）
- **时区**：Quartz Cron 强制 `Asia/Shanghai`
- **Misfire**：推荐 `DoNothing`（节点宕机后丢弃过期任务，避免 12:00 任务 13:00 补跑）

### 4. 多租户数据隔离

- **数据库层**：`user_id` 索引 + 所有查询 WHERE `user_id = ?`
- **应用层**：`@PreAuthorize("@userAuthz.canAccess(#userId)")` 注解 + `UserContext` ThreadLocal
- **JWT 携带**：`userId` 写在 claims，服务端用 ThreadLocal 注入当前用户
- **跨租户访问**：管理员 API 用 `@PreAuthorize("hasRole('ADMIN')")` 单独放行

### 5. 订单管理

- **状态机**：
  ```
  PENDING → ADDED_TO_CART → CONFIRMED → PAID → COMPLETED
       ↓         ↓
    FAILED   PAUSED
  ```
- **支付**：永远只"唤起"微信支付 SDK（不代付，符合红线 1）
- **推送**：微信订阅消息（一次性 push），模板 ID 在公众平台申请
- **订单表**：`user_id` / `merchant_id` / `items_json` / `status` / `screenshot_url` / `created_at`
- **关键场景**：
  - Agent 加购成功 → 写订单 `ADDED_TO_CART` → 推订阅消息"请确认付款"
  - 用户支付成功 → 微信支付回调 → 订单 → `PAID`
  - 30 分钟未支付 → 订单 → `EXPIRED`，回收购物车

### 6. 模块边界

```
backend-java/src/main/java/com/mealagent/
├── user/                    # 用户系统（新增）
│   ├── User.java
│   ├── WechatLoginController.java
│   ├── JwtAuthFilter.java
│   ├── SecurityConfig.java
│   └── UserContext.java      # ThreadLocal
├── auth/                    # 鉴权工具（新增）
│   ├── JwtUtil.java
│   └── WechatApiClient.java
├── schedule/                # 调度系统（新增）
│   ├── ScheduleJob.java
│   ├── ScheduleInstance.java
│   ├── MealOrderDispatchJob.java
│   ├── UserLockService.java
│   ├── RetryService.java
│   └── ScheduleController.java
├── order/                   # 订单管理（新增）
│   ├── Order.java
│   ├── OrderStateMachine.java
│   ├── OrderController.java
│   ├── WechatPayController.java
│   └── SubscriptionService.java
├── pool/                    # 模拟器池客户端（新增）
│   ├── PoolClientHttp.java
│   └── PoolSlotService.java
├── common/                  # (已存在) ApiResponse
├── api/HealthController.java # (已存在)
└── MealAgentApplication.java  # (已存在)

agent-python/src/meal_agent/
├── pool/                    # 模拟器池管理（新增）
│   ├── manager.py
│   ├── slot.py
│   └── routes.py            # FastAPI /api/v1/pool/*
├── auth/                    # 美团账号授权（新增）
│   ├── cookie_vault.py      # AES-GCM + HKDF
│   ├── meituan_login.py     # 扫码登录 + cookie 抓取
│   └── cookie_refresh.py
├── tasks/                   # (已存在) 状态机 - 升级为支持多用户
├── ... 已有的 vlm/device/humanize/observer/decision/notify
```

### 7. 数据库新增表

```sql
-- 1. user 表
CREATE TABLE user (
  id              BIGINT       PRIMARY KEY AUTO_INCREMENT,
  unionid         VARCHAR(64)  UNIQUE,
  miniapp_openid  VARCHAR(64)  UNIQUE,
  mp_openid       VARCHAR(64)  UNIQUE,
  nickname        VARCHAR(64),
  avatar_url      VARCHAR(256),
  role            VARCHAR(16)  NOT NULL DEFAULT 'USER',
  status          VARCHAR(16)  NOT NULL DEFAULT 'ACTIVE', -- ACTIVE/BANNED
  created_at      DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at      DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
);

-- 2. user_preference 表（用户的口味/忌口/不吃的店）
CREATE TABLE user_preference (
  user_id         BIGINT       PRIMARY KEY,
  budget_max      DECIMAL(8,2),
  taste_tags      JSON,                  -- ["辣","清淡"]
  avoid_merchants JSON,                  -- ["美团商家ID列表"]
  delivery_addr   VARCHAR(256),
  updated_at      DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
);

-- 3. schedule_job + schedule_instance + shedlock (见 3.1 Scheduler 调研)
-- 4. order 表
CREATE TABLE `order` (
  id              BIGINT       PRIMARY KEY AUTO_INCREMENT,
  user_id         BIGINT       NOT NULL,
  merchant_id     VARCHAR(64)  NOT NULL,
  merchant_name   VARCHAR(128),
  items_json      JSON         NOT NULL,
  total_amount    DECIMAL(8,2),
  status          VARCHAR(16)  NOT NULL,  -- PENDING/ADDED_TO_CART/CONFIRMED/PAID/COMPLETED/FAILED/EXPIRED
  screenshot_url  VARCHAR(256),
  wx_prepay_id    VARCHAR(64),  -- 微信预支付单
  created_at      DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at      DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  KEY idx_user_status (user_id, status)
);

-- 5. meituan_account 表（每个用户一个美团账号）
CREATE TABLE meituan_account (
  user_id         BIGINT       PRIMARY KEY,
  cookie_blob     VARBINARY(2048) NOT NULL,  -- AES-GCM 加密
  expires_at      DATETIME,
  last_login_at   DATETIME,
  status          VARCHAR(16)  NOT NULL DEFAULT 'ACTIVE'  -- ACTIVE/EXPIRED/INVALID
);
```

### 8. RabbitMQ 拓扑扩展

按 ADR 0003 基础上扩展：

```
exchange: meal.task
  ├── queue: meal.task.<user_id>  (每用户一队列，N 个)
  └── DLQ: meal.task.dlq          (失败 3 次的死信)

exchange: meal.result
  └── queue: meal.result          (Java 端消费，写订单状态)

exchange: meal.handoff             (新增 - 验证码/风控走 handoff)
  └── queue: meal.handoff.<user_id>
```

## 理由

### 为什么 per-user 独占模拟器（不共享池 + 切换账号）？
- 美团/微信通过 `device_id` / `IMEI` / 微信 device profile 关联账号
- 共享设备 = 100 用户关联 = 100 倍风控触发率
- per-user 是底线（虽然资源消耗大），其他优化都是在这个底线之上

### 为什么 Cookie 必须加密存（不能用明文 + 文件权限）？
- Redis 快照泄露 = 全量用户账号裸奔
- 运维误操作 `dump` 容器 = 同上
- Envelope Encryption（per-user key 派生）是金融级标准做法
- 成本极低：HKDF + AES-GCM 单次加密 < 1ms

### 为什么用 Quartz 集群 + ShedLock + MQ 三层（不只用 XXL-JOB）？
- XXL-JOB 需要独立部署 Admin 服务，对本项目"任务 = 往 MQ 发一条消息"是杀鸡用牛刀
- 团队无 XXL-JOB 运维经验
- Quartz JDBC JobStore + ShedLock 双保险 + MQ 用户队列是 Java 生态最成熟的多租户调度方案
- 每层职责单一：Quartz 管"何时触发"、ShedLock 管"用户串行"、MQ 管"任务下发"

### 为什么 Refresh Token 一次性 + 旋转（不是无限续期）？
- 防止 Refresh Token 泄露后被无限复用
- 旧 jti 进 Redis 黑名单（TTL = 剩余有效期）
- 用户主动登出时批量撤销

### 为什么订阅消息而不是公众号模板消息？
- 小程序场景下订阅消息是唯一合规的主动触达方式
- 公众号模板消息已下线
- 用户主动订阅一次推一次，符合"不骚扰"原则

## 代价

1. **K8s 资源消耗**：每用户 2-4 CPU + 4-8GB RAM，1000 用户需要 80 节点（按 1 节点 32 vCPU 估算）
2. **Cookie 加密/解密开销**：单次 < 1ms，可忽略
3. **Quartz 集群管理**：3 节点最小集群，单点故障会触发 misfire
4. **多租户查询性能**：所有 API 强制带 `user_id`，未命中索引会全表扫描
5. **跨端 token 设计复杂度**：claims 加 `clientType` 字段，未来扩展要兼容

## 备选方案

### 备选 A：单租户做外包服务（不做多租户）
- 优点：实现最简，不做用户系统
- 缺点：违反 4 决策的"对外服务化产品"
- 结论：舍弃

### 备选 B：账号密码登录为主（不用微信）
- 优点：跨端简单
- 缺点：用户要记密码，转化率低
- 结论：舍弃

### 备选 C：共享模拟器池 + 切换账号
- 优点：资源消耗低
- 缺点：风控触发率 100 倍，必死
- 结论：舍弃

### 备选 D：纯 Spring @Scheduled + ShedLock
- 优点：依赖最少
- 缺点：无法持久化定时任务定义，无法查询历史执行
- 结论：舍弃

### 备选 E：XXL-JOB 调度
- 优点：国内成熟方案
- 缺点：需独立 Admin 部署，团队无运维经验
- 结论：舍弃（Quartz 集群更轻）

## 参考

- [architecture.md §5 关键技术约束红线](../architecture.md#5-关键技术约束红线)
- [ADR 0001：语言栈选型](./0001-语言栈选型.md)
- [ADR 0003：Java 与 Python 通信方式](./0003-Java与Python通信方式.md)
- [ADR 0004：Agent 阶段 2 架构](./0004-agent-architecture.md)
- 阶段 3.1 三路调研（WeChat / Pool / Scheduler RESEARCH 报告）
