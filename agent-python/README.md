# agent-python

Meal-Agent Agent 服务：操控 Android 模拟器执行美团自动点餐。按 [ADR 0001](../../docs/adr/0001-语言栈选型.md) 选型。

## 技术栈

- Python 3.12
- FastAPI 0.110+（同步控制 HTTP）
- pika（RabbitMQ 客户端 — 按 [ADR 0003](../../docs/adr/0003-Java与Python通信方式.md)）
- uiautomator2（ADB 操控）
- loguru（日志）
- Pydantic Settings（配置）

## 启动

```bash
# 1. 安装依赖
pip install -e ".[dev]"

# 2. 复制环境变量
cp .env.example .env
# 编辑 .env 填入真实配置

# 3. 启动开发服务
uvicorn meal_agent.main:app --reload --host 0.0.0.0 --port 8000

# 4. 验证
curl http://localhost:8000/api/v1/health
```

## 端口

- HTTP：8000
- 全局前缀：`/api/v1`

## 目录结构

```
src/meal_agent/
├── main.py            # FastAPI 入口
├── config.py          # Pydantic Settings
└── api/
    └── health.py      # /api/v1/health
```

## 当前状态

阶段 1 骨架 — 仅 `/api/v1/health` 一个端点。
后续阶段会增加：任务消费、ADB 操控、VLM 决策等模块。
