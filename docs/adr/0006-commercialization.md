# ADR 0006：阶段 4 商业化合规架构设计

> 状态：已采纳 · 2026-06-03 · 阶段 4 决策

## 背景

阶段 0-3 完成了从想法到多租户 SaaS 的全栈架构与代码实现。阶段 4 目标：让产品可以正式对外售卖。

阶段 4 必须解决 4 个核心问题：
1. **怎么收钱** — 微信支付真实接入 + 订阅制计费
2. **怎么触达** — 微信订阅消息 + 用户运营
3. **怎么不被封** — 美团风控应对（账号降级 / IP 池 / 行为多样性）
4. **怎么不出事** — Prometheus 监控 + 告警

详见 4.1 调研（WeChat Pay 调研已交付；订阅/合规/风控/监控基于行业最佳实践）。

## 决策

### 1. 微信支付（v3 API）

- **API 版本**：v3（统一 JSON + RSA 签名 + AES-256-GCM 加密）
- **接入方式**：`com.github.wechatpay-apiv3:wechatpay-java 0.2.16`（已加 pom.xml，阶段 3 已 mock）
- **切换**：application.yml `wechat.pay.enabled: false → true`，配 MCH_ID / APIv3 密钥 / 商户 API 证书序列号 / 商户私钥 / 微信支付平台证书
- **3 大职责**：
  - `WechatPayService.createJsapiOrder` — 统一下单（金额单位是**分**）
  - `WechatPayService.parseAndVerifyCallback` — 回调验签 + 解密 resource.ciphertext
  - `WechatPayService.createRefund` — 退款（双向证书 + 异步回调）
- **订单状态机集成**（沿用阶段 3）：
  - `OrderService.attachPrepayId` — 下单成功后存 wx_prepay_id
  - `OrderService.markPaidByCallback` — 回调验签成功后 PENDING → CONFIRMED → PAID
  - `OrderService.markFailedByRefund` — 退款回调 → PAID → REFUNDED
- **幂等**：
  - 统一下单用 `out_trade_no`（业务订单号）做幂等
  - 回调用 `transaction_id` 去重
- **沙箱测试**：
  - 申请沙箱商户号 + 沙箱密钥
  - ngrok 内网穿透到 NotifyUrl（必须是 HTTPS）
  - 沙箱 NotifyUrl 需在微信支付商户平台白名单

### 2. 订阅消息

- **类型**：一次性订阅（用户每次操作前 `wx.requestSubscribeMessage` 拉授权）
- **关键节点推送**（4 个时机）：
  - **加购成功**：模板 `meal_added_to_cart` → "您的外卖已加购完成，请在小程序确认付款"
  - **30 分钟未支付**：定时扫描 → 模板 `order_expired` → "订单 X 已过期，下次见"
  - **风控触发**：模板 `risk_handoff` → "请在手机上完成验证"
  - **失败汇总**：每天 19:00 → 模板 `daily_failure_summary` → "今日 N 单失败，原因汇总"
- **代码集成**：
  - `SubscriptionService.send(templateId, userOpenId, data)` — 走 `subscribeMessage.send` 接口
  - `SubscriptionService.batchSendDailyFailureSummary()` — @Scheduled 每天 19:00 触发
- **模板申请**：微信公众平台 → 订阅消息 → 公共模板库 → 选"餐饮"类目

### 3. 计费模型（订阅制）

- **3 个套餐**：
  - **FREE**：免费试用 7 天，每天 1 单上限
  - **PRO**：¥19/月，每天 5 单，享智能拟人化增强
  - **TEAM**：¥99/月，无限单，享团队管理 + 优先风控资源
- **数据模型**：`subscription` 表（user_id, plan, started_at, expires_at, 卡密来源）+ `user.subscription_status` 字段
- **支付流程**：PRO/TEAM 通过卡密或微信支付购买 → 后端激活
- **降级策略**：过期后自动降为 FREE，调度系统检查用户套餐决定并发上限
- **退款**：7 天无理由退款（合规要求），过 7 天按剩余天数比例退

### 4. 美团风控

- **账号健康度评分**：
  - 输入：最近 7 天异常次数 / 验证码次数 / 登录态失效 / 加购成功率
  - 输出：HEALTHY（健康）/ RISKY（风险）/ CRITICAL（危急）
  - 阈值：异常 > 3/天 = RISKY，> 5/天 = CRITICAL
- **自动降级**：
  - RISKY → 24h 冷却 + 调度频率降为 50%
  - CRITICAL → 7d 冷却 + 通知用户"建议更换美团账号"
- **IP 池**：
  - 商用代理 IP（芝麻 / 蘑菇 / 青果）¥0.01-0.05/IP
  - 接入：模拟器 HTTP 代理 + Agent 转发
  - 失败重试时换 IP（同一账号 1 小时内最多用 3 个不同 IP）
- **行为多样性增强**（在阶段 2 拟人化基础上）：
  - 搜索关键词：从历史 + 偏好 + "上次没选的" 三池随机
  - 浏览路径：随机加 1-2 个不相关商家的"路过"动作
  - 套餐选择：偏好占 60%，随机 20%，"上次没选" 20%
- **设备指纹**：
  - redroid 镜像固定
  - MAC 地址每次启动随机
  - IMEI 字段 mock 一个稳定值（不要真随机，避免被识别为"换设备"）

### 5. 监控告警

- **指标采集**：
  - Java：`Micrometer` + Spring Boot Actuator
  - Python：`prometheus_client` + `/metrics` 端点
- **关键指标**（10 个）：
  - `meal_agent_orders_total{status="success|failed|expired"}`
  - `meal_agent_vlm_cost_yuan_total{model}`
  - `meal_agent_vlm_calls_per_order`（分布）
  - `meal_agent_emulator_slots{state="warm|busy|dead|draining"}`
  - `meal_agent_user_active{role="user|admin"}`
  - `meal_agent_schedule_fire_total{status}`
  - `meal_agent_jwt_issued_total{client_type}`
  - `meal_agent_pool_acquire_seconds`（直方图）
  - `meal_agent_pay_callback_seconds`（直方图）
  - `meal_agent_orders_paid_total`（按天）
- **Grafana 仪表盘**（5 个核心面板）：
  - 订单面板：成功率 / 失败原因分布 / 状态机耗时
  - 成本面板：VLM Token / 每订单成本 / 总开销
  - 模拟器面板：槽位分布 / 心跳 / 失败转移
  - 用户面板：DAU / 套餐分布 / 调度数
  - 调度面板：Quartz 触发 / ShedLock 等待 / 失败重试
- **告警策略**（4 条）：
  - 订单成功率 < 80% 持续 5min → 钉钉
  - VLM 单订单成本 > ¥0.15 → 钉钉
  - 模拟器 DEAD > 5 → 钉钉
  - 支付回调 5xx > 10% → 钉钉
- **告警通道**：钉钉 / 企业微信 webhook（不推荐用邮件，运营响应慢）

### 6. 隐私合规

- **个保法 (PIPL) 合规**：
  - 个人信息清单：微信 openid / 微信 unionid / 美团 cookie（加密）/ 位置可选
  - 用户同意：首次登录弹"隐私政策 + 用户协议"双勾选
  - 撤回同意：菜单"删除账号" → 后端清理所有 user_id 关联数据（MySQL 软删 + Redis 清缓存 + MinIO 清截图）
  - 数据本地化：服务器全部国内地域
- **数据安全法 (DSL) 合规**：
  - 数据分类：敏感（美团 cookie）/ 一般（偏好 / 昵称）
  - 加密：已实装 AES-GCM（阶段 3）
  - 审计日志：谁在什么时候访问了哪个 user_id 的 cookie
- **合规文档**：
  - `docs/legal/privacy-policy.md`
  - `docs/legal/terms-of-service.md`
- **Cookie 告知**：小程序首次进入弹"本应用使用加密 Cookie 维持美团登录态"

### 7. 模块边界

```
backend-java/src/main/java/com/mealagent/
├── pay/                     # 微信支付（新增）
│   ├── WechatPayService.java
│   ├── WechatPayController.java
│   ├── PaymentCallbackController.java
│   ├── RefundCallbackController.java
│   └── WechatPayConfig.java
├── subscription/            # 订阅消息（新增）
│   ├── SubscriptionService.java
│   ├── SubscriptionTemplate.java  # 枚举
│   └── DailySummaryJob.java       # @Scheduled 每天 19:00
├── billing/                 # 计费（新增）
│   ├── Subscription.java
│   ├── BillingPlan.java     # 枚举 FREE/PRO/TEAM
│   ├── BillingService.java
│   ├── RedeemCodeService.java
│   ├── BillingController.java
│   └── PlanLimitService.java
├── risk/                    # 风控（新增）
│   ├── AccountHealthService.java
│   ├── DegradationService.java
│   ├── IpPoolService.java
│   └── RiskMetrics.java
├── metrics/                 # 监控（新增）
│   ├── PrometheusConfig.java
│   ├── OrderMetrics.java
│   ├── VlmMetrics.java
│   └── PoolMetrics.java
└── legal/                   # 合规文档（resources 目录）
    ├── privacy-policy.md
    └── terms-of-service.md

agent-python/src/meal_agent/
├── risk/                    # 风控（新增）
│   ├── ip_pool.py
│   ├── behavior_diversity.py
│   └── account_health.py
├── metrics/                 # 监控（新增）
│   └── prometheus_exporter.py
└── ... 已有的 9 个模块

docs/legal/                  # 合规文档
├── privacy-policy.md
└── terms-of-service.md

docker/
├── prometheus.yml           # Prometheus 抓取配置
├── alertmanager.yml         # 告警路由
└── grafana/
    └── dashboards/
        ├── orders.json
        ├── cost.json
        ├── pool.json
        ├── users.json
        └── schedule.json
```

### 8. 数据库新增表

```sql
-- 1. subscription 订阅表
CREATE TABLE subscription (
  id              BIGINT       PRIMARY KEY AUTO_INCREMENT,
  user_id         BIGINT       NOT NULL,
  plan            VARCHAR(16)  NOT NULL,  -- FREE/PRO/TEAM
  started_at      DATETIME     NOT NULL,
  expires_at      DATETIME     NOT NULL,
  source          VARCHAR(16)  NOT NULL,  -- CARD/PAY/TRIAL
  card_id         BIGINT,                -- 关联卡密
  pay_order_id    BIGINT,                -- 关联微信支付订单
  created_at      DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
  KEY idx_user (user_id),
  KEY idx_expires (expires_at)
);

-- 2. redeem_code 卡密表
CREATE TABLE redeem_code (
  id              BIGINT       PRIMARY KEY AUTO_INCREMENT,
  code            VARCHAR(32)  UNIQUE NOT NULL,
  plan            VARCHAR(16)  NOT NULL,  -- PRO/TEAM
  duration_days   INT          NOT NULL,  -- 30/365
  status          VARCHAR(16)  NOT NULL DEFAULT 'UNUSED',  -- UNUSED/USED/EXPIRED
  used_by         BIGINT,
  used_at         DATETIME,
  created_at      DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
  KEY idx_status (status)
);

-- 3. account_health 账号健康度
CREATE TABLE account_health (
  user_id         BIGINT       PRIMARY KEY,
  health          VARCHAR(16)  NOT NULL DEFAULT 'HEALTHY',  -- HEALTHY/RISKY/CRITICAL
  anomaly_7d      INT          NOT NULL DEFAULT 0,
  captcha_7d      INT          NOT NULL DEFAULT 0,
  login_fail_7d   INT          NOT NULL DEFAULT 0,
  cart_success_7d INT          NOT NULL DEFAULT 0,
  cooldown_until  DATETIME,
  updated_at      DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
);

-- 4. audit_log 审计日志（合规）
CREATE TABLE audit_log (
  id              BIGINT       PRIMARY KEY AUTO_INCREMENT,
  actor_id        BIGINT       NOT NULL,  -- 谁（userId / adminId / JOB）
  action          VARCHAR(64)  NOT NULL,  -- VIEW_COOKIE / UPDATE_PREF / DELETE_USER
  target_user_id  BIGINT,                -- 对谁
  ip              VARCHAR(64),
  user_agent      VARCHAR(256),
  created_at      DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
  KEY idx_target (target_user_id),
  KEY idx_actor (actor_id)
);
```

## 理由

### 为什么用 v3 API 不用 v2？
- v2 已废弃，2024-12-31 后商户必须升级 v3
- v3 签名更安全（RSA 非对称）
- v3 加密更强（AES-256-GCM vs v2 的 AES-128-CBC）
- 文档清晰，SDK 友好

### 为什么订阅制而不是按单付费？
- 订阅制用户粘性高、收入稳定
- LTV（生命周期价值）远高于按单付费
- 用户决策成本低（一次决策、长期使用）
- 国内 SaaS 主流模式

### 为什么风控要"账号健康度评分"而不是简单黑名单？
- 灰度降级比一刀切好：RISKY 用户还能用，只是慢一点
- 给用户挽回的窗口（RISKY → 7 天无异常 → HEALTHY）
- 商业上更友好（不直接 ban 掉付费用户）

### 为什么监控用 Prometheus + Grafana 而不是云厂商 SaaS？
- 自建成本低（Prometheus 本身免费）
- 数据自主可控（合规）
- 与 K8s 集成最自然
- 钉钉/企业微信 webhook 自带告警

### 为什么个保法合规要点是"撤回同意删除数据"？
- 法律规定用户有"被遗忘权"
- 实装 = "删除账号"功能：MySQL 软删 + Redis 清 + MinIO 清
- 不实装 = 违法（最高 5000 万或上年营收 5% 罚款）

## 代价

1. **微信支付商户号申请**：需要营业执照 + 对公账户，1-2 周审核
2. **订阅消息模板申请**：每个模板 1-3 天审核，可能被拒（描述不清晰）
3. **IP 池成本**：商用代理 IP ¥0.01-0.05/次，1 万用户每月 ¥300-1500
4. **监控存储**：Prometheus TSDB 增长快（10 指标 × 30 天 × 1 万用户 ≈ 1TB），需要配置 retention
5. **合规法务**：隐私政策 + 用户协议需要法务审核（初版可 AI 起草 + 律师 review）

## 备选方案

### 备选 A：用支付宝 / 银联
- 优点：支付通道更全
- 缺点：小程序不支持（必须用微信支付）
- 结论：舍弃

### 备选 B：按单付费
- 优点：用户决策门槛低
- 缺点：粘性差、收入不可预测
- 结论：舍弃

### 备选 C：云监控（Datadog / 阿里云 ARMS）
- 优点：免运维
- 缺点：成本高（按指标收费）、数据出境风险
- 结论：舍弃（自建 Prometheus）

### 备选 D：风控走"封号"（不降级）
- 优点：实现简单
- 缺点：付费用户被 ban 会差评、流失
- 结论：舍弃（用健康度评分）

## 参考

- [architecture.md §5 关键技术约束红线](../architecture.md#5-关键技术约束红线)
- [ADR 0001-0005：5 个核心决策](./)
- 阶段 4.1 调研（WeChat Pay 已交付；Subscription/Privacy/Risk/Monitoring 基于行业最佳实践）
- 微信支付 v3 官方文档：pay.weixin.qq.com/wiki/doc/apiv3/
- 微信订阅消息：developers.weixin.qq.com/miniprogram/dev/api-backend/open-api/subscribe-message/subscribeMessage.send.html
- 个保法 PIPL：中华人民共和国个人信息保护法（2021-08-20 通过，2021-11-01 施行）
- 数据安全法 DSL：中华人民共和国数据安全法（2021-06-10 通过，2021-09-01 施行）
