# Meal-Agent Docker 编排

## 一键启动

```bash
# 1. 复制环境变量
cp .env.example .env
# 按需编辑 .env

# 2. 起所有服务
docker compose -f docker-compose.dev.yml --env-file .env up -d

# 3. 查看状态
docker compose -f docker-compose.dev.yml ps

# 4. 查看日志
docker compose -f docker-compose.dev.yml logs -f backend-java agent-python
```

## 端口一览

| 服务 | 端口 | 说明 |
|------|------|------|
| MySQL | 3306 | 数据库 |
| Redis | 6379 | 缓存/锁 |
| RabbitMQ AMQP | 5672 | 消息队列（按 ADR 0003）|
| RabbitMQ 管理后台 | 15672 | http://localhost:15672 |
| MinIO API | 9000 | 对象存储 |
| MinIO Console | 9001 | http://localhost:9001 |
| Java 后端 | 8080 | http://localhost:8080 |
| Python Agent | 8000 | http://localhost:8000 |
| Vue 后台 | 5173 | 由本地 `pnpm dev` 启动 |

## Vue 前端为什么没进容器？

开发期 Vite 需要 HMR，挂载卷性能差且调试不便。开发期在主机跑 `pnpm dev` 即可。
生产期用 `Dockerfile.admin-vue` + Nginx 单独部署。

## Android 模拟器怎么接？

模拟器需要 ADB 与 Agent 通信。两种方式：

- **本地开发**：在主机起模拟器，Agent 容器通过 `network_mode: host` 或 `adb connect host.docker.internal:5555` 连接
- **生产部署**：用云手机服务（如阿里云无影、华为云手机）

阶段 1 不涉及，阶段 2 再补 Docker 配置。
