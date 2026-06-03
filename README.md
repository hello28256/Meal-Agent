# 🍱 Meal-Agent

> 用 AI Agent 帮你**随机点外卖 + 定时下单**的微信小程序

## 这个项目解决什么？

打开外卖 App 翻看 10 分钟，最后还是点那几家常吃的几个套餐 — 这种"选择疲劳"是真实痛点。

Meal-Agent 用 AI Agent 操控美团 App：

- **打破惯性**：基于偏好+历史，**随机**抽选商家和套餐
- **省时省心**：到点自动加购，弹小程序让你**人脸确认付款**
- **不碰黑产**：不调美团 API，纯 UI 自动化（类似 Manus 的 Agent 思路）

## 项目结构

```
Meal-Agent/
├── backend-java/          # Java 业务服务（Spring Boot 3）    端口 8080
├── agent-python/          # Python Agent 服务（FastAPI）       端口 8000
├── admin-vue/             # 运营管理后台（Vue 3 + Vite）        端口 5173
├── miniprogram-wechat/    # 微信小程序（用户端）
├── docker/                # docker-compose 编排
├── proto/                 # 共享 Protobuf 契约（Java/Python）
└── docs/                  # 架构设计
    ├── architecture.md    # 整体架构（C4 + 时序图）
    └── adr/               # 架构决策记录
        ├── 0001-语言栈选型.md
        ├── 0002-前后端通信协议.md
        └── 0003-Java与Python通信方式.md
```

## 技术栈

| 角色 | 选型 | 理由 |
|------|------|------|
| 业务服务 | Java 17 + Spring Boot 3.2 | 强事务、成熟生态 |
| Agent 服务 | Python 3.12 + FastAPI | AI/ADB 生态无敌 |
| 运营后台 | Vue 3 + Vite + Element Plus | 贴合现状，组件全 |
| 用户端 | 微信原生小程序 | VLM 看截图兼容性最好 |
| 持久化 | MySQL 8 + Redis 7 + RabbitMQ 3.13 | — |
| 部署 | Docker | — |

详细见 [docs/adr/0001-语言栈选型.md](./docs/adr/0001-语言栈选型.md)

## 5 分钟启动

### 前置条件

- Docker + Docker Compose
- JDK 17、Maven 3.9+ （Java 本地开发用）
- Python 3.12+ （Agent 本地开发用）
- Node.js 20+、pnpm 或 npm（Vue 本地开发用）
- 微信开发者工具（小程序本地开发用）

### 一键起开发环境

```bash
# 1. 复制环境变量
cp docker/.env.example docker/.env

# 2. 启 MySQL / Redis / RabbitMQ / MinIO / Java / Python
cd docker
docker compose -f docker-compose.dev.yml --env-file .env up -d

# 3. 启 Vue 后台（不进容器，本地起）
cd ../admin-vue
pnpm install
pnpm dev
# → http://localhost:5173

# 4. 启 Java 后端（不进容器，热重载）
cd ../backend-java
./mvnw spring-boot:run
# → http://localhost:8080/api/v1/health

# 5. 启 Python Agent（不进容器）
cd ../agent-python
pip install -e ".[dev]"
cp .env.example .env
uvicorn meal_agent.main:app --reload --host 0.0.0.0 --port 8000
# → http://localhost:8000/api/v1/health

# 6. 微信小程序：用「微信开发者工具」打开 miniprogram-wechat/ 目录
```

### 验证

打开浏览器：
- http://localhost:8080/api/v1/health → 应返回 `{"code":0,...}`
- http://localhost:8000/api/v1/health → 应返回 `{"code":0,...}`
- http://localhost:5173 → Vue 仪表盘应显示 Java 后端"UP"

打开 [http://localhost:15672](http://localhost:15672) 看 RabbitMQ 管理后台（账号 `meal_agent` / 密码 `meal_agent_dev`）。

## 关键架构约束（红线）

详见 [docs/architecture.md §5](./docs/architecture.md#5-关键技术约束红线)

- 🔒 **Agent 永远不代付** — 最后一步必须人脸/密码
- 💰 **VLM 只在关键决策点介入** — Token 成本控制
- 👥 **多租户账号严格隔离** — 防止一被风控牵连其他用户
- 🎭 **拟人化策略必做** — 降低美团风控触发

## 路线图

| 阶段 | 状态 | 目标 |
|------|------|------|
| **0. 架构基线** | ✅ 完成 | 4 个核心决策落 ADR |
| **1. MVP 骨架** | 🚧 进行中 | 5 个子模块 Hello World |
| 2. Agent 智能化 | ⏳ 待启动 | VLM 决策 + 拟人化 + 异常恢复 |
| 3. 多租户化 | ⏳ 待启动 | 用户系统 + 模拟器池 + 调度 |
| 4. 商业化合规 | ⏳ 待启动 | 计费 / 隐私 / 风控 / 监控 |

## 文档索引

- [整体架构](./docs/architecture.md)
- [ADR 0001: 多语言栈选型](./docs/adr/0001-语言栈选型.md)
- [ADR 0002: 前后端通信协议](./docs/adr/0002-前后端通信协议.md)
- [ADR 0003: Java 与 Python 通信方式](./docs/adr/0003-Java与Python通信方式.md)
- [Docker 编排说明](./docker/README.md)

## 风险与免责

- 美团 App 的 UI 自动化**可能触发风控**，需要严格的拟人化策略
- 本项目仅做技术探索，**不对外提供代下单服务**会触碰美团用户协议
- 作者不对因使用本项目导致的账号封禁、法律问题负责

## License

MIT
