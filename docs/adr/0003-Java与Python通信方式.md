# ADR 0003：Java 业务服务与 Python Agent 的通信方式

> 状态：已采纳 · 2026-06-02 · 阶段 0 决策

## 背景

Java 业务服务和 Python Agent 是两个独立进程，未来还会横向扩展为 **Agent 池**（多个 Agent 并行处理多用户任务）。需要决定：

- 任务**下发**走什么（同步 HTTP / 异步 MQ？）
- 状态**查询/控制**走什么
- 消息**契约**怎么定义（JSON / Protobuf？）
- 如何支持未来 Agent 池的**水平扩展**

## 决策

**混合方案：RabbitMQ（异步任务）+ HTTP REST（同步控制）**

| 场景 | 通道 | 理由 |
|------|------|------|
| 任务下发（"给用户 X 点午餐"）| **RabbitMQ** | 异步、解耦、可重试、削峰 |
| 状态查询（"这个任务跑到哪了"）| **HTTP** | 同步、低延迟、简单 |
| 控制命令（暂停 / 恢复 / 取消）| **HTTP** | 需要 ACK |
| 任务完成回执 | **RabbitMQ**（反向队列）| Agent → Java |
| 健康检查 / 心跳 | **HTTP** | 每 5s 一次 |

### 队列设计

```
Java 业务服务                          Python Agent(s)
    │                                       │
    │  publish to queue                     │
    ├──────────▶ [exchange: meal.task]      │
    │             │                          │
    │             ▼                          │
    │       [queue: meal.task.<user_id>]    │
    │             │                          │
    │             └──── consume ────────────▶│
    │                                       │ 执行任务
    │                                       │
    │                                       │ publish to queue
    │◀──── consume ─── [exchange: meal.result]│
    │                                       │
```

- **直接队列（不用通用 queue）**：`meal.task.<user_id>`，每个用户一个队列
  - 简单路由：Agent 启动时声明自己负责的 queue
  - **优势**：天然支持"每个用户任务串行"（避免同一用户被并发操控）
  - **代价**：用户量大时队列多，但本项目是服务化产品，用户量级可控
- **结果队列**：`meal.result`，所有 Agent 共享，Java 端消费

### 消息体（Protobuf）

定义在 `proto/meal_task.proto`：

```proto
syntax = "proto3";
package meal;

message MealTask {
  string task_id = 1;
  string user_id = 2;
  TaskType type = 3;          // ORDER / CANCEL / RESUME
  int64 scheduled_at = 4;     // 毫秒时间戳
  UserPreference preference = 5;
  string callback_url = 6;    // 失败时通知用户
}

message UserPreference {
  repeated string exclude_merchants = 1;  // 不吃的店
  string budget_max = 2;
  repeated string taste_tags = 3;          // 辣/清淡
  string delivery_address = 4;
}
```

**为什么 Protobuf 而不是 JSON？**
- 消息体需要双语言解析（Java + Python），Protobuf 一次定义两边用
- 体积小（任务频繁时省网络）
- 字段强类型，未来加字段兼容性好

### Java 端关键依赖

```xml
<dependency>
    <groupId>com.google.protobuf</groupId>
    <artifactId>protobuf-java</artifactId>
</dependency>
<dependency>
    <groupId>org.springframework.boot</groupId>
    <artifactId>spring-boot-starter-amqp</artifactId>
</dependency>
```

### Python 端关键依赖

```toml
[dependencies]
fastapi = "^0.110"
uvicorn = "^0.27"
pika = "^1.3"             # RabbitMQ 客户端
protobuf = "^4.25"
uiautomator2 = "^3.0"     # ADB 操控
```

## 理由

### 任务下发为什么走 MQ？
- **异步**：下单任务 60-180s，不能让 HTTP 请求挂 3 分钟
- **可重试**：Agent 崩溃后任务重新入队
- **削峰**：12:00 高峰期任务堆积由队列缓冲
- **可观测**：队列长度 = 等待中任务数，直接接监控

### 状态查询为什么用 HTTP？
- 查询频率低（用户/后台看进度），不需要常驻连接
- HTTP 简单调试
- MQ 不适合查询（消息消费即销毁）

### 为什么每个用户一个队列？
- 同一用户任务必须**串行**（不能两个 Agent 同时操控同一美团账号 → 必封号）
- 用户级队列天然保证串行（一个队列只有一个消费者）
- 用户量在服务化产品阶段（万级以下）完全 hold 得住

### 为什么用 Protobuf？
- 双语言共享 schema，避免 JSON 的字段名拼写错误
- 体积小（任务消息含偏好，每次下发要省字节）
- 演进友好（`optional` 字段加新功能不破坏兼容）

## 代价

1. **多一个中间件依赖（RabbitMQ）**
   - 开发环境要起 MQ
   - 团队要懂 MQ 概念（exchange/queue/binding）

2. **Protobuf 编译链**
   - Java：`protoc` 插件 + maven 集成
   - Python：`protoc` 命令行
   - CI 要包含 protoc 步骤

3. **用户级队列方案在用户量爆炸时会爆**
   - 缓解：未来超过 10 万用户时，改用"虚拟队列 + 分布式锁"
   - 当前规模不需要考虑

4. **Java 调 Python HTTP 同步控制有失败重试问题**
   - 缓解：HTTP 调用带幂等键（task_id），Agent 端去重

## 备选方案

### 备选 A：纯 HTTP REST（不下发到 MQ）
- 优点：最简单、无 MQ
- 缺点：HTTP 长连接挂死；任务堆积没缓冲；不可重试
- 结论：舍弃

### 备选 B：gRPC（同步双工）
- 优点：低延迟、强类型、流式
- 缺点：任务下发 3 分钟挂不住 gRPC stream；长连接管理复杂
- 结论：舍弃

### 备选 C：Redis Stream
- 优点：比 MQ 轻量
- 缺点：消息可靠性不如 RabbitMQ；不适合任务关键链路
- 结论：作为轻量通知可用，核心任务链不用

### 备选 D：Kafka
- 优点：高吞吐、消息可重放
- 缺点：项目初期吞吐根本用不到 Kafka；运维重
- 结论：未来如果做事件溯源再考虑

## 参考

- [architecture.md §4 核心数据流](../architecture.md#4-核心数据流定时下单)
- [ADR 0001：语言栈选型](./0001-语言栈选型.md)
- [ADR 0002：前后端通信协议](./0002-前后端通信协议.md)
