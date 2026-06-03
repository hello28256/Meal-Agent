# backend-java

Meal-Agent 业务服务（用户/订单/调度/计费/风控），按 [ADR 0001](../../docs/adr/0001-语言栈选型.md) 选型。

## 技术栈

- JDK 17（运行时兼容 JDK 17+）
- Spring Boot 3.2.5
- Spring Data JPA（MySQL）
- Spring Data Redis + **Redisson 3.27.2**（分布式锁 / 原子操作）
- Spring AMQP（RabbitMQ — 按 [ADR 0003](../../docs/adr/0003-Java与Python通信方式.md)）
- Spring Security 6（`SecurityFilterChain` Bean，按 [ADR 0005 §1](../../docs/adr/0005-multi-tenant.md)）
- **JJWT 0.12.6**（HS256 + `verifyWith` / `parseSignedClaims` 新 API）
- **Spring WebFlux**（`WebClient` 调 `code2session`）
- **Quartz** + **ShedLock**（按 [ADR 0005 §3](../../docs/adr/0005-multi-tenant.md)）
- Protobuf（与 Python Agent 共享 `../proto/`）
- Lombok 1.18.42（**注意：JDK 25 工具链下不能用 1.18.30**）

## 启动

```bash
# 1. 起依赖（开发环境用 docker-compose）
cd ../docker && docker compose -f docker-compose.dev.yml up -d mysql redis rabbitmq

# 2. 初始化数据库 schema
mysql -h localhost -P 3306 -u root -p < ../docs/sql/001_user.sql

# 3. 本地跑
./mvnw spring-boot:run

# 4. 验证
curl http://localhost:8080/api/v1/health
```

## 端口

- HTTP：8080
- 全局前缀：`/api/v1`

## 当前状态 — 阶段 3

### 已实现

- **用户系统（按 ADR 0005 §1）**
  - `POST /api/v1/auth/wx-login` — 微信 code 登录（Redis SETNX 防重放 + code2session + 双 Token 颁发）
  - `POST /api/v1/auth/refresh` — Refresh Token 旋转（旧 jti 进 Redis 黑名单）
  - `POST /api/v1/auth/logout` — 撤销当前 token
  - `GET  /api/v1/users/me` — 当前用户信息
  - `PUT  /api/v1/users/me` — 更新昵称/头像
  - `GET  /api/v1/users/me/preferences` — 取口味/忌口
  - `PUT  /api/v1/users/me/preferences` — 更新偏好
- **多租户隔离**
  - `UserContext` ThreadLocal 注入当前 userId
  - `UserAuthz#canAccess(userId)` 配合 `@PreAuthorize("@userAuthz.canAccess(#userId)")`
- **JWT 鉴权**（按 ADR 0005 §1）
  - 双 Token：Access 2h / Refresh 30d
  - Claims：`sub` (userId) / `role` (USER/ADMIN/JOB) / `cli` (MP/WEB/JOB) / `jti` / `iat` / `exp` / `typ` (access/refresh)
  - HS256 签名（密钥 ≥ 32 字节，从 `jwt.secret` 读取）
  - 一次性 Refresh Token + 旋转（黑名单 key: `jwt:bl:{jti}`）
- **微信小程序集成**（按 ADR 0002 §4）
  - `WechatApiClient#code2Session` — WebClient 调 `jscode2session`
  - 字段：`appid` / `secret` / `unionid` / `openid` / `session_key`
- **MySQL 表**（按 ADR 0005 §7 + 文档 `docs/sql/001_user.sql`）
  - `user` — unionid 主键策略 + 3 个 openid 唯一索引 + role/status
  - `user_preference` — 口味 JSON / 不吃的店 JSON / 配送地址 / 金额上限

### 待实现

- 调度系统（Quartz Job + ShedLock + MQ，下一阶段）
- 订单模块（订单表 + 状态机 + 支付唤起）
- 模拟器池客户端
- 微信支付 / 订阅消息 / WebSocket 推送

## 配置文件

`src/main/resources/application.yml` 集中管理：

- `wechat.miniapp.appid/secret` — 微信小程序凭据
- `jwt.secret/issuer/ttl` — JWT 签名密钥 / 颁发者 / 过期
- `redisson.address/password/database` — Redisson 连接
- `spring.quartz.*` — Quartz 集群配置（按 ADR 0005 §3）
- `spring.shedlock.*` — ShedLock 用户级串行锁

> **生产环境**：所有密钥必须从环境变量 / KMS 注入，禁止硬编码。开发环境的占位符见 `application-dev.yml`。
